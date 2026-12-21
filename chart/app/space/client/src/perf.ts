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

// Exact bar index for an epoch, -1 when the epoch is not a
// bar in this dataset (FVG/trend anchors outside the loaded
// window paint nothing, same as timeToCoordinate null).
export function exactIdx(epochs: number[], epoch: number): number {
  const i = nearestIdx(epochs, epoch);
  return epochs[i] === epoch ? i : -1;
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
