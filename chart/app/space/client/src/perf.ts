// Perf batches 1-4 (Tony Dec 20 2026), pure helpers so the
// precompute unit-tests like cursor.ts/pick.ts/live.ts.
// Core render() carries the same logic (precomputeDataset /
// nearestIdx); this is the Space port, not a second design.

export interface MidDot {
  i: number;
  mid: number;
  bull: boolean;
  hi: number;
  lo: number;
}

interface BarLike {
  open: number;
  close: number;
}

// Midpoint defended dots for closed bars, O(n) once per
// dataset instead of O(n^2) on every paint: suffix min/max
// of closed closes. Bull defended iff no later closed close
// under the midpoint, bear mirrored; the live candle (last
// bar) is excluded from the suffix and from the dots, it
// never undefends and its own dot is computed per paint
// from the ticking candle. Same dots the old per-paint scan
// produced (verified against it in perf.test.ts).
export function computeMidDots(data: BarLike[]): MidDot[] {
  const n = data.length;
  const sufMin = new Array<number>(n + 1).fill(Infinity);
  const sufMax = new Array<number>(n + 1).fill(-Infinity);
  for (let j = n - 2; j >= 0; j--) {
    const c = data[j]?.close ?? Infinity;
    sufMin[j] = Math.min(c, sufMin[j + 1] ?? Infinity);
    sufMax[j] = Math.max(c, sufMax[j + 1] ?? -Infinity);
  }
  const dots: MidDot[] = [];
  for (let i = 0; i < n - 1; i++) {
    const r = data[i];
    if (!r) continue;
    const mid = (r.open + r.close) / 2;
    const bull = r.close >= r.open;
    const defended = bull
      ? (sufMin[i + 1] ?? Infinity) >= mid
      : (sufMax[i + 1] ?? -Infinity) <= mid;
    if (defended) {
      dots.push({
        i,
        mid,
        bull,
        hi: Math.max(r.open, r.close),
        lo: Math.min(r.open, r.close),
      });
    }
  }
  return dots;
}

// Nearest bar index by epoch, binary search over the
// precomputed epoch array. Ties keep the earlier bar, same
// as the old linear scan's strict <.
export function nearestIdx(epochs: number[], epoch: number): number {
  let lo = 0;
  let hi = epochs.length - 1;
  if (hi < 0) return 0;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if ((epochs[m] ?? Infinity) < epoch) lo = m + 1;
    else hi = m;
  }
  const prev = epochs[lo - 1];
  const cur = epochs[lo];
  if (
    lo > 0 &&
    prev !== undefined &&
    cur !== undefined &&
    Math.abs(prev - epoch) <= Math.abs(cur - epoch)
  ) {
    return lo - 1;
  }
  return lo;
}

// Fractional bar index for an exact timestamp (live-trade
// entry anchoring, Tony Dec 20 2026): a fill inside a bar
// paints inside that bar, proportionally, on every timeframe
// (21:53 PT fill = 79% across its 30m bar, 24% across the
// daily), instead of nearestIdx snapping it to a bar start up
// to half a period away. Before the first bar clamps to 0;
// past the last bar extrapolates by the last spacing, capped
// one bar out (a fill cannot be past the live bar's end).
export function fractionalIdx(epochs: number[], epoch: number): number {
  const n = epochs.length;
  if (n === 0) return 0;
  const first = epochs[0] ?? 0;
  if (epoch <= first) return 0;
  const last = epochs[n - 1] ?? first;
  if (epoch >= last) {
    const prev = epochs[n - 2];
    const spacing = prev !== undefined && last > prev ? last - prev : 1;
    return Math.min(n - 1 + (epoch - last) / spacing, n);
  }
  let lo = 0;
  let hi = n - 1;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if ((epochs[m] ?? Infinity) <= epoch) lo = m + 1;
    else hi = m;
  }
  const i = lo - 1;
  const start = epochs[i] ?? first;
  const end = epochs[i + 1] ?? start + 1;
  return end > start ? i + (epoch - start) / (end - start) : i;
}

// Fractional logical index for a persisted drawing anchor
// (Tony Dec 26 2026 cross-timeframe bug): the stored anchor
// time is exact (drawn on a smaller timeframe, e.g. a 30m
// 02:30 high), so on a larger timeframe it paints at its
// real intrabar position, never snapped to the nearest bar
// start (which displaced it up to half a larger bar and
// changed the slope). Inside the loaded window it
// interpolates between the containing bars; outside it
// extrapolates by the edge spacing (tfSecs fallback), so a
// line anchored before the window still crosses at the
// right slope, capped at maxIdx on the future side (the
// future-slot horizon). Same linear time->x convention as
// manage.ts epochLogical (bar starts at bar centers), so a
// hand ray and an imported overlay on the same anchors
// paint identical geometry. Session gaps (MES/SPY later)
// interpolate across the gap interval; revisit with grids.
export function anchorLogicalIdx(
  epochs: number[],
  epoch: number,
  tfSecs: number,
  maxIdx: number,
): number {
  const n = epochs.length;
  if (n === 0) return 0;
  const first = epochs[0] ?? 0;
  const last = epochs[n - 1] ?? first;
  if (epoch < first) {
    const spacing =
      n > 1 && (epochs[1] ?? first) > first
        ? (epochs[1] ?? first) - first
        : tfSecs;
    return (epoch - first) / spacing;
  }
  if (epoch >= last) {
    const prev = epochs[n - 2];
    const spacing = prev !== undefined && last > prev ? last - prev : tfSecs;
    return Math.min(n - 1 + (epoch - last) / spacing, maxIdx);
  }
  let lo = 0;
  let hi = n - 1;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if ((epochs[m] ?? Infinity) <= epoch) lo = m + 1;
    else hi = m;
  }
  const i = lo - 1;
  const start = epochs[i] ?? first;
  const end = epochs[i + 1] ?? start + tfSecs;
  return end > start ? i + (epoch - start) / (end - start) : i;
}

// Exact bar index for an epoch, -1 when the epoch is not a
// bar in this dataset (FVG/trend anchors outside the loaded
// window paint nothing, same as timeToCoordinate null).
export function exactIdx(epochs: number[], epoch: number): number {
  const i = nearestIdx(epochs, epoch);
  return epochs[i] === epoch ? i : -1;
}

// Switch-speed warming (Tony Dec 21 2026): after a chart
// settles, the Space prefetches the other timeframes for the
// same symbol (global indicator selection, so one warmed
// payload per TF serves every later switch) nearest-first,
// sequentially at idle, so a TF switch is a client-cache hit
// instead of a server round trip. Pure order helper; the
// scheduling/cancellation lives in App.tsx.
export function tfPrefetchOrder<T extends string>(
  current: T,
  all: readonly T[],
): T[] {
  const idx = all.indexOf(current);
  if (idx < 0) return [...all];
  return all
    .filter((t) => t !== current)
    .sort(
      (a, b) =>
        Math.abs(all.indexOf(a) - idx) - Math.abs(all.indexOf(b) - idx) ||
        all.indexOf(a) - all.indexOf(b),
    );
}

export function midDotsKey(barKey: string, candleCount: number, firstCandleEpoch: number): string {
  return `${barKey}:hist${candleCount}:${firstCandleEpoch}`;
}

// Lazy indicators (Tony Dec 20 2026): midpoint dots compute
// only while selected, cached per symbol/timeframe/closed-bar
// key (core dataset barKey). Toggle off/on or a symbol/TF
// round trip inside the period is a hit; a new closed bar is
// a new key, so stale dots are never served as fresh. Bounded
// LRU-ish (insertion order, hits refresh recency).
export class MidDotsCache {
  private entries = new Map<string, MidDot[]>();
  hits = 0;
  computations = 0;

  constructor(private maxEntries = 20) {}

  ensure(
    selected: boolean,
    symbol: string,
    tf: string,
    barKey: string,
    data: BarLike[],
  ): MidDot[] {
    if (!selected) return [];
    const key = `${symbol}:${tf}:${barKey}:midpoints`;
    const hit = this.entries.get(key);
    if (hit) {
      this.hits++;
      this.entries.delete(key);
      this.entries.set(key, hit);
      return hit;
    }
    this.computations++;
    const dots = computeMidDots(data);
    this.entries.set(key, dots);
    while (this.entries.size > this.maxEntries) {
      const oldest = this.entries.keys().next().value;
      if (oldest === undefined) break;
      this.entries.delete(oldest);
    }
    return dots;
  }

  get size(): number {
    return this.entries.size;
  }
}

// No loading text (Tony Dec 21 2026): fade is sufficient
// and clean. Switch and cold start show no Loading text,
// banner, or overlay; the switch fade below is the only
// transition signal (cold start simply paints when data
// lands). Only a failed first load gets a surface: the
// error panel, when nothing is painted. Errors over a
// painted chart and stale-cache/upstream serves keep
// their banner in App.tsx. History prepend is silent.
export type ChartErrorSurface = "none" | "error-panel";

export function chartErrorSurface(args: {
  shown: "none" | "matching" | "mismatched";
  error: boolean;
}): ChartErrorSurface {
  return args.shown === "none" && args.error ? "error-panel" : "none";
}

// Switch fade (Tony Dec 21 2026): instant cache-hit
// ticker/TF switches swapped the whole chart in one frame
// and felt jarring. The chart layers dim on pick and fade
// back when the matching payload paints; no data is
// delayed and no loading text ever shows. Tuned same day after BTC->LTC cached felt
// instant: 0.55 dim cleared in the same paint it was set
// (cache hit resolves before a dimmed frame can show), so
// the fade was imperceptible. Now the new chart paints
// immediately dimmed to 0.40, the dim holds at least
// 150ms from the pick (~9 frames at 60fps, switchFade-
// ClearDelayMs), then opacity eases back over 260ms.
// Data paint is never held, only the opacity clear. A
// slow load fades the old chart out over 110ms and
// clears immediately once resolved past the
// hold. Cold start (nothing painted), re-picking the
// shown view, and prefers-reduced-motion never dim. Core
// render() carries the same dim/hold/fade-in constants
// for its synchronous TF switch (transition delay holds
// the dim; no fade-out phase: every TF is preloaded).
export const SWITCH_FADE_DIM_OPACITY = 0.4;
export const SWITCH_FADE_OUT_MS = 110;
export const SWITCH_FADE_HOLD_MS = 150;
export const SWITCH_FADE_IN_MS = 260;

export function switchFadeDimOnPick(args: {
  paintedKey: string | null;
  nextKey: string;
  reducedMotion: boolean;
}): boolean {
  return (
    !args.reducedMotion &&
    args.paintedKey !== null &&
    args.paintedKey !== args.nextKey
  );
}

// The dim clears exactly when the switch resolves: the
// matching payload paints (fade in over the new chart) or
// the load fails (old chart back to full strength under
// the error banner). A mismatched payload still fetching
// stays dimmed; history prepend and same-view refresh
// never set the dim in the first place.
export function switchFadeClear(args: {
  shown: "none" | "matching" | "mismatched";
  error: boolean;
}): boolean {
  return args.shown === "matching" || args.error;
}

// Minimum dimmed duration: how long to wait before
// clearing the dim once the switch resolves. Null means
// not resolved yet (stay dimmed); 0 means clear now (the
// hold already elapsed during a slow load); a positive
// value is the remaining hold for a cache hit that
// resolved before a dimmed frame could be perceived.
export function switchFadeClearDelayMs(args: {
  dimStartedAt: number;
  now: number;
  shown: "none" | "matching" | "mismatched";
  error: boolean;
}): number | null {
  if (!switchFadeClear({ shown: args.shown, error: args.error }))
    return null;
  return Math.max(0, SWITCH_FADE_HOLD_MS - (args.now - args.dimStartedAt));
}

export function switchFadeStyle(dimmed: boolean): {
  opacity: number;
  transitionProperty: string;
  transitionDuration: string;
  transitionTimingFunction: string;
} {
  return {
    opacity: dimmed ? SWITCH_FADE_DIM_OPACITY : 1,
    transitionProperty: "opacity",
    transitionDuration: `${dimmed ? SWITCH_FADE_OUT_MS : SWITCH_FADE_IN_MS}ms`,
    transitionTimingFunction: "ease-out",
  };
}

// Last-view save (Dec 21 2026 bug: closed on BTC 1d,
// reopened on LTC 1d). The 700ms latest-wins debounce meant
// a quick close could kill the app before the save request
// even started; the hide flush only began it then. Saves now
// start immediately on pick, serialized so rapid flipping
// cannot land out of order: one in flight, only the latest
// queued pick follows it. flush() on hide starts a queued
// pick if the in-flight slot is somehow free.
export class LastViewSaver<V> {
  private inFlight: V | null = null;
  private pending: V | null = null;

  constructor(
    private send: (view: V) => Promise<unknown>,
    private onError: () => void = () => {},
  ) {}

  queue(view: V): void {
    if (this.inFlight !== null) {
      this.pending = view;
      return;
    }
    this.start(view);
  }

  flush(): void {
    if (this.inFlight === null && this.pending !== null) {
      const next = this.pending;
      this.pending = null;
      this.start(next);
    }
  }

  private start(view: V): void {
    this.inFlight = view;
    let result: Promise<unknown>;
    try {
      result = this.send(view);
    } catch {
      result = Promise.reject(new Error("save failed"));
    }
    result
      .catch(() => this.onError())
      .finally(() => {
        this.inFlight = null;
        this.flush();
      });
  }
}
