// RSI pane math + warmup/collapse helpers (Tony Dec 24 2026,
// backlog R1-R5). RSI computes client-side from the loaded
// closes, like midpoints: turning it on never reloads the
// chart, changes the candle cache, or slows startup while
// off. Wilder smoothing, the same construction as
// TradingView's ta.rsi (RMA of gains / RMA of losses, each
// RMA seeded with the simple average of its first period):
// first value at index `period` (15 closes for RSI 14), then
// avg = (avg * (period - 1) + current) / period. RSI Avg is
// the simple average of the last 14 RSI values, first value
// at index 27. Nulls, never made-up values, where history
// is too short.

export const RSI_PERIOD = 14;
export const RSI_AVG_PERIOD = 14;
// Background warmup target (Tony Dec 24 2026: eventually
// consistent): first paint uses the normal 180-bar window,
// then older history chunks load in the background until
// about 500 bars feed the RSI, so the value converges to
// TradingView's deep-history number. RSI may shift slightly
// after load; that is accepted.
export const RSI_WARMUP_BARS = 500;
// Collapsed state is per device (backlog decision 5, Tony
// picked B): localStorage, never the server toggle set, so
// the pane can be open on desktop and collapsed on the phone.
export const RSI_COLLAPSED_KEY = "chart-rsi-collapsed";

export function parseRsiCollapsed(raw: string | null): boolean {
  return raw === "1";
}

function rsiFromAvgs(avgGain: number, avgLoss: number): number {
  if (avgLoss === 0) return avgGain === 0 ? 50 : 100;
  if (avgGain === 0) return 0;
  return 100 - 100 / (1 + avgGain / avgLoss);
}

export function computeRsi(
  closes: readonly number[],
  period: number = RSI_PERIOD,
): (number | null)[] {
  const out: (number | null)[] = new Array(closes.length).fill(null);
  if (period < 1 || closes.length <= period) return out;
  let avgGain = 0;
  let avgLoss = 0;
  for (let i = 1; i <= period; i++) {
    const change = (closes[i] as number) - (closes[i - 1] as number);
    if (change > 0) avgGain += change;
    else avgLoss -= change;
  }
  avgGain /= period;
  avgLoss /= period;
  out[period] = rsiFromAvgs(avgGain, avgLoss);
  for (let i = period + 1; i < closes.length; i++) {
    const change = (closes[i] as number) - (closes[i - 1] as number);
    const gain = change > 0 ? change : 0;
    const loss = change < 0 ? -change : 0;
    avgGain = (avgGain * (period - 1) + gain) / period;
    avgLoss = (avgLoss * (period - 1) + loss) / period;
    out[i] = rsiFromAvgs(avgGain, avgLoss);
  }
  return out;
}

// Simple moving average of RSI (Tony: 14-period). Null until
// a full window of non-null RSI values exists; a null inside
// the window (warmup prefix) keeps the average null, never a
// partial average over fewer values.
export function computeRsiAvg(
  rsi: readonly (number | null)[],
  period: number = RSI_AVG_PERIOD,
): (number | null)[] {
  const out: (number | null)[] = new Array(rsi.length).fill(null);
  if (period < 1) return out;
  let sum = 0;
  let count = 0;
  for (let i = 0; i < rsi.length; i++) {
    const value = rsi[i];
    if (value !== null && value !== undefined) {
      sum += value;
      count++;
    }
    if (i >= period) {
      const leaving = rsi[i - period];
      if (leaving !== null && leaving !== undefined) {
        sum -= leaving;
        count--;
      }
    }
    if (count === period) out[i] = sum / period;
  }
  return out;
}

// Latest (live-bar) value, or null when history is too short.
export function lastRsiValue(
  values: readonly (number | null)[],
): number | null {
  return values.length > 0 ? (values[values.length - 1] ?? null) : null;
}

export function formatRsi(value: number | null): string {
  return value === null ? "—" : value.toFixed(2);
}

// Free RSI-pane cursor (Tony Dec 24 2026): in the RSI pane
// the cursor is free vertically, no snapping to the RSI/Avg
// lines (or OHLC); horizontal movement still snaps to the
// bar-slot center like the main pane, and the legend readout
// still shows the cursor bar's RSI/Avg. The free position is
// an RSI-scale value clamped to the fixed 0-100 scale, so a
// pointer in the pane margins or time-axis row pins the
// horizontal line to the nearest scale edge instead of
// reading past it.
export function clampRsiCursorValue(
  value: number | null | undefined,
): number | null {
  if (value === null || value === undefined || !Number.isFinite(value))
    return null;
  return Math.max(0, Math.min(100, value));
}

// Relative glide in the RSI pane: the cursor value moves by
// the finger's vertical travel converted through the pane's
// pixels-per-RSI-unit, clamped to the scale. A missing scale
// (pane mid-mount) leaves the value where it was.
export function glideRsiCursorValue(
  startValue: number,
  dyPx: number,
  pxPerUnit: number,
): number {
  const start = clampRsiCursorValue(startValue) ?? 50;
  if (!Number.isFinite(dyPx) || !Number.isFinite(pxPerUnit) || pxPerUnit <= 0)
    return start;
  return clampRsiCursorValue(start - dyPx / pxPerUnit) ?? start;
}

export interface RsiCursorTarget {
  // Snapped bar slot the vertical line stands on (future
  // slots included), or null when no cursor is up.
  idx: number | null;
  // Value the RSI crosshair's horizontal line/label sits at:
  // the free pointer/finger value when the cursor is being
  // driven from the RSI pane, else the cursor bar's RSI
  // (main-pane cursor readout, unchanged), else null (no
  // crosshair: warmup/future bar with no free value).
  crosshairValue: number | null;
  // True when crosshairValue is the free RSI-pane position:
  // paint shows the horizontal line and hides the on-line
  // marker then, so nothing reads as snapped.
  free: boolean;
  // Legend readout: the cursor bar's RSI/Avg while the
  // cursor is up (null on warmup/future bars, like the OHLC
  // readout blanks there), else the live values.
  legendRsi: number | null;
  legendAvg: number | null;
}

export function rsiCursorTarget(args: {
  showCursor: boolean;
  hoverIdx: number | null;
  barCount: number;
  rsiValues: readonly (number | null)[];
  rsiAvgValues: readonly (number | null)[];
  freeValue: number | null;
  currentRsi: number | null;
  currentAvg: number | null;
}): RsiCursorTarget {
  const { showCursor, hoverIdx, barCount } = args;
  if (!showCursor || hoverIdx === null || hoverIdx < 0 || barCount <= 0) {
    return {
      idx: null,
      crosshairValue: null,
      free: false,
      legendRsi: args.currentRsi,
      legendAvg: args.currentAvg,
    };
  }
  const inData = hoverIdx < barCount;
  const legendRsi = inData ? (args.rsiValues[hoverIdx] ?? null) : null;
  const legendAvg = inData ? (args.rsiAvgValues[hoverIdx] ?? null) : null;
  const freeValue = clampRsiCursorValue(args.freeValue);
  return {
    idx: hoverIdx,
    crosshairValue: freeValue ?? legendRsi,
    free: freeValue !== null,
    legendRsi,
    legendAvg,
  };
}

// RSI pane vertical scale (Tony Dec 24 2026): a fixed
// 0-100 axis smushes the line into the middle band where
// RSI usually lives, so the pane autoscales to the visible
// bars' RSI (and Avg, while shown) with padding. The axis
// stays honest: labels read true RSI values and the guide
// lines sit at their true 20/50/80. The 20 and 80 guides
// must always be visible (Tony, same day: "I'd like the
// 80 and 20 to always be visible"), so the range always
// spans at least the guides plus a small margin past each
// (flat 50 reads 18-82) and expands past a guide only
// when the visible RSI/Avg does, with the usual padding
// beyond the data extreme. That is the most vertical
// spread the always-visible guides allow. Clamping at
// 0/100 only trims padding past the scale ends; it can
// never push a guide or a data value off-pane.
// Current-value pills are the library's last-value labels
// on the same scale, exact at any range.
export const RSI_GUIDE_LOW = 20;
export const RSI_GUIDE_HIGH = 80;
const RSI_GUIDE_MARGIN = 2;

export function rsiScaleRange(
  min: number,
  max: number,
): { minValue: number; maxValue: number } {
  if (!Number.isFinite(min) || !Number.isFinite(max) || max < min)
    return { minValue: 0, maxValue: 100 };
  const pad = Math.max(2, (max - min) * 0.1);
  const lo = Math.max(
    0,
    Math.min(RSI_GUIDE_LOW - RSI_GUIDE_MARGIN, min - pad),
  );
  const hi = Math.min(
    100,
    Math.max(RSI_GUIDE_HIGH + RSI_GUIDE_MARGIN, max + pad),
  );
  return { minValue: lo, maxValue: hi };
}

// Scale range for the bars in [fromIdx, toIdx] (fractional
// logical range, future slots clamped away): min/max over
// the RSI values there plus the Avg values when avgValues
// is passed (Avg shown), warmup nulls skipped. No values
// in view (all warmup/future) keeps the full 0-100.
export function rsiVisibleScaleRange(
  rsiValues: readonly (number | null)[],
  avgValues: readonly (number | null)[] | null,
  fromIdx: number,
  toIdx: number,
): { minValue: number; maxValue: number } {
  const n = rsiValues.length;
  const from = Math.max(0, Math.floor(Math.min(fromIdx, toIdx)));
  const to = Math.min(n - 1, Math.ceil(Math.max(fromIdx, toIdx)));
  let min = Number.POSITIVE_INFINITY;
  let max = Number.NEGATIVE_INFINITY;
  for (let i = from; i <= to; i++) {
    for (const v of [rsiValues[i], avgValues?.[i]]) {
      if (v === null || v === undefined || !Number.isFinite(v)) continue;
      if (v < min) min = v;
      if (v > max) max = v;
    }
  }
  if (!Number.isFinite(min) || !Number.isFinite(max))
    return { minValue: 0, maxValue: 100 };
  return rsiScaleRange(min, max);
}

// Background warmup gate: fetch another older chunk only
// while RSI is on, the loaded window is still short of the
// target, and history is not exhausted/capped. The caller
// adds its own guards (same symbol/TF painted, page visible,
// no chunk already in flight).
export function shouldWarmupRsi(args: {
  enabled: boolean;
  loaded: number;
  exhausted: boolean;
}): boolean {
  return (
    args.enabled &&
    args.loaded > RSI_PERIOD &&
    args.loaded < RSI_WARMUP_BARS &&
    !args.exhausted
  );
}
