// Chunked history prepend (Tony Dec 21 2026): initial load
// stays 180 bars; panning near the left edge fetches older
// 180-bar chunks (core history_payload, Bitunix endTime)
// up to a hard cap. Pure helpers so edge/merge/range logic
// unit-tests like perf.ts; scheduling lives in App.tsx.
// Constants mirror core HISTORY_* in analysis_chart.py.

import { clampZoomWidth } from "./gesture";

export const HISTORY_CHUNK_BARS = 180;
export const HISTORY_MAX_BARS = 1980;
export const HISTORY_EDGE_BARS = 30;
// Trends are the expensive group (core computes them over
// the latest 540-bar window); when selected, a left-edge
// load waits for the pan to settle instead of recomputing
// per range event. Trends off (the default) loads at once.
export const HISTORY_TREND_DEBOUNCE_MS = 250;

export interface HistoryCandle {
  time: string | number;
  open: number;
  high: number;
  low: number;
  close: number;
}

export function historyEpoch(row: HistoryCandle): number {
  return typeof row.time === "number"
    ? row.time
    : Math.floor(Date.parse(row.time) / 1000);
}

export function shouldLoadHistory(args: {
  rangeFrom: number | null;
  loaded: number;
  loading: boolean;
  exhausted: boolean;
}): boolean {
  return (
    args.rangeFrom !== null &&
    args.rangeFrom < HISTORY_EDGE_BARS &&
    args.loaded > 0 &&
    args.loaded < HISTORY_MAX_BARS &&
    !args.loading &&
    !args.exhausted
  );
}

export function nextHistoryLimit(loaded: number): number {
  return Math.max(
    0,
    Math.min(HISTORY_CHUNK_BARS, HISTORY_MAX_BARS - loaded),
  );
}

// Prepend merge: dedupe by bar epoch, already-loaded row
// wins (live/revised bar never regresses), ascending sort,
// cap keeps the newest bars. `added` is the net new count
// the visible range shifts by so the view does not jump.
export function mergeHistoryRows<T extends HistoryCandle>(
  existing: T[],
  older: T[],
  maxRows = HISTORY_MAX_BARS,
): { rows: T[]; added: number; capped: boolean } {
  const byEpoch = new Map<number, T>();
  for (const row of older) byEpoch.set(historyEpoch(row), row);
  for (const row of existing) byEpoch.set(historyEpoch(row), row);
  let rows = [...byEpoch.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([, row]) => row);
  if (rows.length > maxRows) rows = rows.slice(-maxRows);
  return {
    rows,
    added: Math.max(0, rows.length - existing.length),
    capped: rows.length >= maxRows,
  };
}

export function shiftRangeByAdded(
  range: { from: number; to: number },
  added: number,
): { from: number; to: number } {
  return { from: range.from + added, to: range.to + added };
}

// Net new bars actually entering the pane. A history chunk
// payload already contains merged rows (prev 180 -> 360:
// shift 180); a base refetch (toggle/bar close) re-merged
// over loaded history contains the same 360 rows (shift 0).
// Shifting by the chunk's `added` / merge `added` on every
// dataset apply double-shifted opens and jumped the range
// on toggles (Tony Dec 21 2026, flaky Opens).
export function netHistoryShift(
  sameView: boolean,
  prevLoaded: number,
  nextLoaded: number,
): number {
  return sameView ? Math.max(0, nextLoaded - prevLoaded) : 0;
}

// Defended opens identity is the start epoch, never the
// payload idx: idx is relative to the row set core computed
// over (base 180 vs merged history), so carrying/shifting it
// across prepend or toggle merges paints ticks on wrong
// candles. Resolve exact epoch in the loaded rows; -1 when
// the anchor bar is not loaded (never nearest-guess).
export function resolveOpenIndexes(
  opens: { start: string | number }[],
  epochs: number[],
): number[] {
  const byEpoch = new Map<number, number>();
  epochs.forEach((epoch, i) => byEpoch.set(epoch, i));
  return opens.map((o) => {
    const epoch =
      typeof o.start === "number"
        ? o.start
        : Math.floor(Date.parse(o.start) / 1000);
    return byEpoch.get(epoch) ?? -1;
  });
}

// Return-to-current / Reset View (Tony Dec 21 2026): the
// current bars sit with a 2-bar right offset, like the
// initial range. Default count is the opening count:
// mobile last 60, desktop the 180-bar initial load (never
// fitContent after history prepends, which would show the
// whole prepended stack). Mirrors core render() helpers.
export const CURRENT_RIGHT_OFFSET_BARS = 2;
export const DEFAULT_VISIBLE_BARS_MOBILE = 60;
export const DEFAULT_VISIBLE_BARS_DESKTOP = 180;

export interface LogicalRange {
  from: number;
  to: number;
}

export function defaultVisibleBars(
  isMobile: boolean,
  loaded: number,
): number {
  return Math.max(
    0,
    Math.min(
      loaded,
      isMobile
        ? DEFAULT_VISIBLE_BARS_MOBILE
        : DEFAULT_VISIBLE_BARS_DESKTOP,
    ),
  );
}

// >> visibility (Tony Dec 23 2026): the button got in the
// way while projecting into the future, so it never shows
// there, however far right the view goes. It only appears
// scrolling back through history, and only once the view
// is at least this many bars behind the current position
// (latest bar + right offset): 15 bars is a quarter of the
// 60-bar phone screen, so small nudges back stay clean and
// a deliberate history scroll gets the return shortcut.
export const RETURN_BUTTON_AFTER_BARS = 15;

export function isScrolledBack(
  range: LogicalRange | null,
  loaded: number,
): boolean {
  if (range === null || loaded <= 0) return false;
  const currentTo = loaded + CURRENT_RIGHT_OFFSET_BARS;
  return range.to <= currentTo - RETURN_BUTTON_AFTER_BARS;
}

// >> : keep the current zoom/bar count, shift to current.
export function currentBarsRange(
  range: LogicalRange | null,
  loaded: number,
  isMobile: boolean,
): LogicalRange {
  const width = range
    ? clampZoomWidth(range.to - range.from)
    : defaultVisibleBars(isMobile, loaded) +
      CURRENT_RIGHT_OFFSET_BARS;
  const to = loaded + CURRENT_RIGHT_OFFSET_BARS;
  return { from: to - width, to };
}

// Reset View: current bars at the default bar count.
export function resetViewRange(
  isMobile: boolean,
  loaded: number,
): LogicalRange {
  const to = loaded + CURRENT_RIGHT_OFFSET_BARS;
  return {
    from:
      to -
      (defaultVisibleBars(isMobile, loaded) +
        CURRENT_RIGHT_OFFSET_BARS),
    to,
  };
}

// Session chunk cache identity: a repeat load of the same
// chunk under the same selection/bar is a hit; a new bar,
// toggle, symbol, or TF is a different key, never stale.
export function historyCacheKey(args: {
  symbol: string;
  tf: string;
  before: number;
  indicatorKey: string;
  barKey: string;
  loaded: number;
}): string {
  return [
    "history",
    args.symbol,
    args.tf,
    args.before,
    args.indicatorKey,
    args.barKey,
    args.loaded,
  ].join(":");
}
