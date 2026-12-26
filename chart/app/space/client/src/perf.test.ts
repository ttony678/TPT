import { describe, expect, test } from "bun:test";
import {
  chartErrorSurface,
  LastViewSaver,
  computeMidDots,
  exactIdx,
  fractionalIdx,
  midDotsKey,
  MidDotsCache,
  anchorLogicalIdx,
  nearestIdx,
  switchFadeClear,
  switchFadeClearDelayMs,
  switchFadeDimOnPick,
  switchFadeStyle,
  SWITCH_FADE_DIM_OPACITY,
  SWITCH_FADE_HOLD_MS,
  SWITCH_FADE_IN_MS,
  SWITCH_FADE_OUT_MS,
  tfPrefetchOrder,
} from "./perf";

// Old per-paint O(n^2) defended scan, verbatim semantics:
// live candle excluded as a defender (j < length - 1).
function oldDots(data: { open: number; close: number }[]) {
  const out: { i: number; mid: number }[] = [];
  for (let i = 0; i < data.length - 1; i++) {
    const r = data[i];
    if (!r) continue;
    const mid = (r.open + r.close) / 2;
    let defended = true;
    for (let j = i + 1; j < data.length - 1; j++) {
      const rj = data[j];
      if (!rj) continue;
      if (r.close >= r.open ? rj.close < mid : rj.close > mid) {
        defended = false;
        break;
      }
    }
    if (defended) out.push({ i, mid });
  }
  return out;
}

// Deterministic pseudo-random walk, no fixture dependency.
function walk(n: number, seed: number) {
  let s = seed;
  const rnd = () => {
    s = (s * 1103515245 + 12345) % 2147483648;
    return s / 2147483648;
  };
  const bars: { open: number; close: number }[] = [];
  let price = 100;
  for (let i = 0; i < n; i++) {
    const open = price;
    price = Math.max(1, price * (1 + (rnd() - 0.48) * 0.04));
    bars.push({ open, close: price });
  }
  return bars;
}

describe("computeMidDots", () => {
  test("matches the old O(n^2) scan on random walks", () => {
    for (const [n, seed] of [
      [181, 7],
      [181, 1234],
      [60, 99],
      [500, 2026],
    ] as const) {
      const data = walk(n, seed);
      expect(computeMidDots(data).map(({ i, mid }) => ({ i, mid }))).toEqual(
        oldDots(data),
      );
    }
  });

  test("live candle never undefends, and gets no precomputed dot", () => {
    const data = [
      { open: 100, close: 110 }, // bull, mid 105
      { open: 110, close: 108 }, // closed, above mid
      { open: 108, close: 50 }, // live crash through mid
    ];
    const dots = computeMidDots(data);
    expect(dots.map((d) => d.i)).toContain(0);
    expect(dots.map((d) => d.i)).not.toContain(2);
  });

  test("bear defended mirrored, empty/short data safe", () => {
    expect(computeMidDots([])).toEqual([]);
    expect(computeMidDots([{ open: 10, close: 9 }])).toEqual([]);
    const data = [
      { open: 110, close: 100 }, // bear, mid 105
      { open: 100, close: 102 },
      { open: 102, close: 103 }, // live
    ];
    expect(computeMidDots(data).map((d) => d.i)).toContain(0);
  });
});

describe("nearestIdx / exactIdx", () => {
  const epochs = [0, 60, 120, 180, 240];
  test("nearest with ties to the earlier bar", () => {
    expect(nearestIdx(epochs, 0)).toBe(0);
    expect(nearestIdx(epochs, 90)).toBe(1); // tie 60/120 -> earlier
    expect(nearestIdx(epochs, 91)).toBe(2);
    expect(nearestIdx(epochs, -50)).toBe(0);
    expect(nearestIdx(epochs, 9999)).toBe(4);
    expect(nearestIdx([], 10)).toBe(0);
  });
  test("exact only on a real bar epoch", () => {
    expect(exactIdx(epochs, 120)).toBe(2);
    expect(exactIdx(epochs, 121)).toBe(-1);
    expect(exactIdx([], 0)).toBe(-1);
  });
});

describe("fractionalIdx (live entry anchoring)", () => {
  // 30m bars; BTC fill Dec 19 21:53:40 PT = 05:53:40 UTC sits
  // 1420s into its 05:30 bar, 79% across, never snapped to the
  // 06:00 bar start the way nearestIdx would put it.
  const bar = 1797744600; // 2026-12-20 05:30 UTC
  const epochs30m = [bar - 3600, bar - 1800, bar, bar + 1800, bar + 3600];
  test("fill paints inside its own bar, proportionally", () => {
    expect(fractionalIdx(epochs30m, bar + 1420)).toBeCloseTo(2 + 1420 / 1800, 10);
    expect(fractionalIdx(epochs30m, bar)).toBe(2);
    expect(fractionalIdx(epochs30m, bar + 900)).toBe(2.5);
  });
  test("same fill on the daily is inside the day bar, not its start", () => {
    const day = 1797724800; // 2026-12-20 00:00 UTC
    const epochs1d = [day - 86400, day, day + 86400];
    expect(fractionalIdx(epochs1d, bar + 1420)).toBeCloseTo(
      1 + (bar + 1420 - day) / 86400,
      10,
    );
  });
  test("clamps before the window, caps one bar past the live bar", () => {
    expect(fractionalIdx(epochs30m, bar - 99999)).toBe(0);
    expect(fractionalIdx(epochs30m, bar + 3600 + 900)).toBe(4.5);
    expect(fractionalIdx(epochs30m, bar + 999999)).toBe(5);
    expect(fractionalIdx([], 10)).toBe(0);
    expect(fractionalIdx([100], 100)).toBe(0);
  });
  test("uneven spacing (weekly live-bar gap) interpolates by epoch", () => {
    expect(fractionalIdx([0, 100, 400], 250)).toBe(1.5);
  });
});

describe("tfPrefetchOrder (switch warming)", () => {
  const all = ["30m", "1h", "4h", "1d", "1w"] as const;
  test("nearest timeframes warm first, current excluded", () => {
    expect(tfPrefetchOrder("1d", all)).toEqual(["4h", "1w", "1h", "30m"]);
    expect(tfPrefetchOrder("30m", all)).toEqual(["1h", "4h", "1d", "1w"]);
    expect(tfPrefetchOrder("4h", all)).toEqual(["1h", "1d", "30m", "1w"]);
  });
  test("unknown current warms everything, input untouched", () => {
    const input = [...all];
    expect(tfPrefetchOrder("2h" as never, input)).toEqual([...all]);
    expect(input).toEqual([...all]);
  });
});

describe("MidDotsCache (lazy midpoints)", () => {
  test("unselected never computes; toggle on computes once per bar", () => {
    const cache = new MidDotsCache();
    const data = walk(181, 7);
    expect(cache.ensure(false, "ETHUSDT", "1d", "bar1", data)).toEqual([]);
    expect(cache.computations).toBe(0);
    const dots = cache.ensure(true, "ETHUSDT", "1d", "bar1", data);
    expect(dots).toEqual(computeMidDots(data));
    expect(cache.computations).toBe(1);
    // Toggle off/on and TF round trip inside the period: hit.
    expect(cache.ensure(false, "ETHUSDT", "1d", "bar1", data)).toEqual([]);
    expect(cache.ensure(true, "ETHUSDT", "1d", "bar1", data)).toBe(dots);
    expect(cache.computations).toBe(1);
    expect(cache.hits).toBe(1);
  });

  test("new bar / symbol / timeframe invalidates by key", () => {
    const cache = new MidDotsCache();
    const data = walk(60, 99);
    cache.ensure(true, "ETHUSDT", "1d", "bar1", data);
    cache.ensure(true, "ETHUSDT", "1d", "bar2", data);
    cache.ensure(true, "BTCUSDT", "1d", "bar2", data);
    cache.ensure(true, "BTCUSDT", "4h", "bar2", data);
    expect(cache.computations).toBe(4);
    expect(cache.size).toBe(4);
  });

  test("history prepend does not serve stale dots after toggle", () => {
    const cache = new MidDotsCache();
    const sym = "BTCUSDT";
    const tf = "1d";
    const bar = "bar1";

    // 180-bar initial load
    const data180 = walk(180, 42);
    const epoch0_180 = 1000;
    const key180 = midDotsKey(bar, 180, epoch0_180);
    const dots180 = cache.ensure(true, sym, tf, key180, data180);
    expect(dots180).toEqual(computeMidDots(data180));
    expect(cache.computations).toBe(1);

    // Toggle flip (indicator on/off/on): hits the 180 entry
    cache.ensure(false, sym, tf, key180, data180);
    const dots180again = cache.ensure(true, sym, tf, key180, data180);
    expect(dots180again).toBe(dots180);
    expect(cache.hits).toBe(1);
    expect(cache.computations).toBe(1);

    // History prepend to 360 bars: older 180 bars prepended
    const older180 = walk(180, 99);
    const data360 = [...older180, ...data180];
    const epoch0_360 = 500;
    const key360 = midDotsKey(bar, 360, epoch0_360);
    const dots360 = cache.ensure(true, sym, tf, key360, data360);
    expect(dots360).toEqual(computeMidDots(data360));
    expect(cache.computations).toBe(2);

    // 180 and 360 dots must differ (indexes shifted)
    expect(dots360).not.toEqual(dots180);

    // Toggle flip after prepend: must use 360-bar entry, not stale 180
    cache.ensure(false, sym, tf, key360, data360);
    const dots360again = cache.ensure(true, sym, tf, key360, data360);
    expect(dots360again).toBe(dots360);
    expect(dots360again).toEqual(computeMidDots(data360));
    expect(cache.hits).toBe(2);
    expect(cache.computations).toBe(2);
  });

  test("midDotsKey varies by count and first epoch, stable for same inputs", () => {
    expect(midDotsKey("b", 180, 1000)).toBe("b:hist180:1000");
    expect(midDotsKey("b", 360, 1000)).not.toBe(midDotsKey("b", 180, 1000));
    expect(midDotsKey("b", 180, 500)).not.toBe(midDotsKey("b", 180, 1000));
    expect(midDotsKey("b", 180, 1000)).toBe(midDotsKey("b", 180, 1000));
  });

  test("bounded: oldest entry evicts", () => {
    const cache = new MidDotsCache(2);
    const data = walk(10, 1);
    cache.ensure(true, "A", "1d", "1", data);
    cache.ensure(true, "A", "1d", "2", data);
    cache.ensure(true, "A", "1d", "3", data);
    expect(cache.size).toBe(2);
    cache.ensure(true, "A", "1d", "1", data);
    expect(cache.computations).toBe(4);
  });
});

describe("chartErrorSurface (no loading text, fade only)", () => {
  test("cold start and switch show no loading surface", () => {
    // Restore/fetch with nothing painted, and a switch
    // over the previous chart: no overlay, no banner.
    expect(chartErrorSurface({ shown: "none", error: false })).toBe("none");
    expect(chartErrorSurface({ shown: "mismatched", error: false })).toBe(
      "none",
    );
    expect(chartErrorSurface({ shown: "matching", error: false })).toBe(
      "none",
    );
  });
  test("failed first load gets the error panel only", () => {
    expect(chartErrorSurface({ shown: "none", error: true })).toBe(
      "error-panel",
    );
    // Error over a painted chart: banner in App, no panel.
    expect(chartErrorSurface({ shown: "mismatched", error: true })).toBe(
      "none",
    );
    expect(chartErrorSurface({ shown: "matching", error: true })).toBe(
      "none",
    );
  });
});

describe("switch fade (instant switch felt jarring)", () => {
  test("dims only a real switch over a painted chart", () => {
    const base = { paintedKey: "LTCUSDT:1d", reducedMotion: false };
    expect(switchFadeDimOnPick({ ...base, nextKey: "BTCUSDT:1d" })).toBe(
      true,
    );
    expect(switchFadeDimOnPick({ ...base, nextKey: "LTCUSDT:4h" })).toBe(
      true,
    );
    // Re-picking the shown view, cold start (nothing
    // painted), and reduced motion never dim.
    expect(switchFadeDimOnPick({ ...base, nextKey: "LTCUSDT:1d" })).toBe(
      false,
    );
    expect(
      switchFadeDimOnPick({
        paintedKey: null,
        nextKey: "BTCUSDT:1d",
        reducedMotion: false,
      }),
    ).toBe(false);
    expect(
      switchFadeDimOnPick({
        ...base,
        nextKey: "BTCUSDT:1d",
        reducedMotion: true,
      }),
    ).toBe(false);
  });
  test("clears on matching payload or error, not mid-fetch", () => {
    expect(switchFadeClear({ shown: "matching", error: false })).toBe(true);
    expect(switchFadeClear({ shown: "mismatched", error: true })).toBe(true);
    expect(switchFadeClear({ shown: "mismatched", error: false })).toBe(
      false,
    );
    expect(switchFadeClear({ shown: "none", error: false })).toBe(false);
  });
  test("perceptible cached fade: hold dim, then gentle in", () => {
    // Tony Dec 21 2026: BTC->LTC cached felt instant at
    // 0.55/160ms with no hold (dim cleared in the paint
    // that set it). Stronger dim, minimum hold, longer in.
    expect(SWITCH_FADE_DIM_OPACITY).toBe(0.4);
    expect(SWITCH_FADE_OUT_MS).toBe(110);
    expect(SWITCH_FADE_HOLD_MS).toBe(150);
    expect(SWITCH_FADE_IN_MS).toBe(260);
    expect(switchFadeStyle(true).opacity).toBe(0.4);
    expect(switchFadeStyle(true).transitionDuration).toBe("110ms");
    expect(switchFadeStyle(false).opacity).toBe(1);
    expect(switchFadeStyle(false).transitionDuration).toBe("260ms");
    // The fade never delays data; no loading text shows.
  });
  test("frame timing: cache hit holds, slow load clears at once", () => {
    const t0 = 10_000;
    // Cache hit resolves in the pick frame: full hold
    // remains, so dimmed new data shows ~9 frames at
    // 60fps before the 260ms fade-in starts.
    expect(
      switchFadeClearDelayMs({
        dimStartedAt: t0, now: t0, shown: "matching", error: false,
      }),
    ).toBe(150);
    // Resolved 16ms later (one frame): 134ms hold left.
    expect(
      switchFadeClearDelayMs({
        dimStartedAt: t0, now: t0 + 16, shown: "matching", error: false,
      }),
    ).toBe(134);
    // Exactly at / past the hold: clear immediately.
    expect(
      switchFadeClearDelayMs({
        dimStartedAt: t0, now: t0 + 150, shown: "matching", error: false,
      }),
    ).toBe(0);
    expect(
      switchFadeClearDelayMs({
        dimStartedAt: t0, now: t0 + 900, shown: "matching", error: false,
      }),
    ).toBe(0);
    // Error resolves too, same hold; unresolved stays dim.
    expect(
      switchFadeClearDelayMs({
        dimStartedAt: t0, now: t0 + 50, shown: "mismatched", error: true,
      }),
    ).toBe(100);
    expect(
      switchFadeClearDelayMs({
        dimStartedAt: t0, now: t0 + 900, shown: "mismatched", error: false,
      }),
    ).toBeNull();
    expect(
      switchFadeClearDelayMs({
        dimStartedAt: t0, now: t0, shown: "none", error: false,
      }),
    ).toBeNull();
  });
});

describe("LastViewSaver (close BTC, reopen BTC)", () => {
  test("pick starts saving immediately, before any close/hide", async () => {
    const sent: string[] = [];
    let release: () => void = () => {};
    const saver = new LastViewSaver<{ symbol: string; tf: string }>(
      (v) => {
        sent.push(v.symbol);
        return new Promise<void>((r) => {
          release = r;
        });
      },
    );
    // Tony picks BTC 1d and closes right away: the save is
    // already in flight, not waiting out a debounce timer
    // that the close would kill.
    saver.queue({ symbol: "BTCUSDT", tf: "1d" });
    expect(sent).toEqual(["BTCUSDT"]);
    saver.flush(); // pagehide: nothing extra to start
    expect(sent).toEqual(["BTCUSDT"]);
    release();
    await Promise.resolve();
  });

  test("rapid flipping serializes latest-wins, never out of order", async () => {
    const sent: string[] = [];
    const releases: (() => void)[] = [];
    const saver = new LastViewSaver<{ symbol: string; tf: string }>((v) => {
      sent.push(v.symbol);
      return new Promise<void>((r) => releases.push(r));
    });
    saver.queue({ symbol: "LTCUSDT", tf: "1d" });
    saver.queue({ symbol: "ETHUSDT", tf: "1d" });
    saver.queue({ symbol: "BTCUSDT", tf: "1d" });
    // Only the first is in flight; ETH is superseded by BTC
    // in the queue and never sent after it.
    expect(sent).toEqual(["LTCUSDT"]);
    releases.shift()?.();
    await Promise.resolve();
    await Promise.resolve();
    expect(sent).toEqual(["LTCUSDT", "BTCUSDT"]);
    releases.shift()?.();
    await Promise.resolve();
  });

  test("a failed save reports and does not wedge the next pick", async () => {
    const sent: string[] = [];
    let errors = 0;
    const saver = new LastViewSaver<{ symbol: string; tf: string }>(
      async (v) => {
        sent.push(v.symbol);
        if (v.symbol === "LTCUSDT") throw new Error("down");
      },
      () => {
        errors++;
      },
    );
    saver.queue({ symbol: "LTCUSDT", tf: "1d" });
    saver.queue({ symbol: "BTCUSDT", tf: "1d" });
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    expect(errors).toBe(1);
    expect(sent).toEqual(["LTCUSDT", "BTCUSDT"]);
  });
});

describe("anchorLogicalIdx (cross-timeframe drawings, Dec 26 2026)", () => {
  // Tony's case: trend anchor drawn on 30m at the Dec 25 2026
  // 02:30 PT high; on 4h nearest snapped to 04:00 and
  // fractional sat right of the wick. Revised: containing
  // bar center (the 00:00 bar whose start swallows 02:30).
  const tf4h = 4 * 3600;
  const bar0 = 1798185600; // arbitrary 4h bar start epoch
  const epochs4h = [bar0 - tf4h, bar0, bar0 + tf4h, bar0 + 2 * tf4h];
  const anchorTime = bar0 + 9000; // 02:30 into the bar0 bar

  test("30m anchor inside a 4h bar maps to containing bar, not nearest", () => {
    expect(anchorLogicalIdx(epochs4h, anchorTime, tf4h, 503)).toBe(1);
    expect(nearestIdx(epochs4h, anchorTime)).toBe(2); // the old bug
    expect(anchorLogicalIdx(epochs4h, bar0, tf4h, 503)).toBe(1);
  });

  test("30m anchor at :30 inside a 1h bar maps to that 1h candle", () => {
    // Tony's Dec 26 2026 screenshot: BTC trend anchor
    // 1798194600 (Dec 25 02:30 PT, the 30m high) sat right
    // of the 1h wick; the containing 1h bar starts
    // 1798192800 (02:00 PT) and carries that same high.
    const epochs1h = [1798189200, 1798192800, 1798196400, 1798200000];
    expect(anchorLogicalIdx(epochs1h, 1798194600, 3600, 679)).toBe(1);
    expect(nearestIdx(epochs1h, 1798194600)).toBe(1); // tie keeps earlier
    expect(fractionalIdx(epochs1h, 1798194600)).toBe(1.5); // the old offset
  });

  test("timeframe roundtrip leaves stored time/price untouched", () => {
    // Drawn on 30m (bar start), viewed on 4h (containing
    // bar), back on 30m: remap only
    // ever rewrites idx, from the exact stored time.
    const epochs30m = Array.from(
      { length: 16 },
      (_, i) => bar0 - 1800 + i * 1800,
    );
    const anchor = { idx: 0, price: 50685, time: anchorTime };
    anchor.idx = anchorLogicalIdx(epochs30m, anchor.time, 1800, 515);
    expect(anchor.idx).toBe(6); // 02:30 bar start on 30m
    anchor.idx = anchorLogicalIdx(epochs4h, anchor.time, tf4h, 503);
    expect(anchor.idx).toBe(1);
    anchor.idx = anchorLogicalIdx(epochs30m, anchor.time, 1800, 515);
    expect(anchor.idx).toBe(6);
    expect(anchor.time).toBe(anchorTime);
    expect(anchor.price).toBe(50685);
  });

  test("containing-bar slope: same-offset anchors keep exact spacing", () => {
    // Anchors 02:30 (50685) and next day 02:30 (52000) on 4h:
    // 6 bars apart exactly, so log slope per bar is
    // log(52000/50685)/6 and the price 3 bars past b follows.
    const a = {
      idx: anchorLogicalIdx(epochs4h, anchorTime, tf4h, 503),
      price: 50685,
    };
    const bTime = anchorTime + 86400;
    const b = {
      idx: anchorLogicalIdx(epochs4h, bTime, tf4h, 503),
      price: 52000,
    };
    expect(b.idx - a.idx).toBeCloseTo(6, 10);
    const slope = (Math.log(b.price) - Math.log(a.price)) / (b.idx - a.idx);
    const edge = b.price * Math.exp(slope * 3);
    // Same value linePriceAtEpoch (manage.ts) gives by epoch.
    const byEpoch =
      a.price *
      Math.exp(
        ((Math.log(b.price) - Math.log(a.price)) / 86400) *
          (bTime + 3 * tf4h - anchorTime),
      );
    expect(edge).toBeCloseTo(byEpoch, 6);
  });

  test("outside the window extrapolates, future capped at horizon", () => {
    // Before first loaded bar: containing extrapolated bar.
    expect(anchorLogicalIdx(epochs4h, bar0 - tf4h - 7200, tf4h, 503)).toBe(-1);
    // Past the live bar: containing future bar.
    expect(anchorLogicalIdx(epochs4h, bar0 + 2 * tf4h + 3600, tf4h, 503)).toBe(3);
    // Far future caps at the horizon, never Infinity.
    expect(anchorLogicalIdx(epochs4h, bar0 + 99999 * tf4h, tf4h, 503)).toBe(
      503,
    );
    expect(anchorLogicalIdx([], anchorTime, tf4h, 503)).toBe(0);
    expect(anchorLogicalIdx([bar0], anchorTime, tf4h, 500)).toBe(0);
  });
});
