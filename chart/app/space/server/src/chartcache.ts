// Durable candle-cache freshness (Tony Dec 22 2026 startup):
// the file cache (core chart_store.py cache.db) lives on the
// privileged host's shadow tree, which is not guaranteed
// durable across invokes, so a cold shadow made every open
// refetch candles from Bitunix through core even inside the
// same period. loadChart now also writes each fetched payload
// to the Space DB chart_cache table and serves it while
// sub-period-fresh. This mirrors core _cached_fresh exactly: a
// dataset fetched inside the current 30m sub-period stays
// correct until that sub-bar closes (computed lines decide
// on closed candles; the live candle's high/low aggregate
// closed 30m bars plus tick sampling). Earlier in the period
// it misses sub-bar extremes that closed while nobody
// watched (Tony Dec 26 2026: LTC 1d low 41.77 served hours
// after Bitunix printed 41.52), and the tick reconcile only
// exacts the latest closed 30m bar, so crossing a 30m
// boundary refetches. Provided it is contiguous (a
// boundary-race gap must refetch, never serve).
export const TF_SECS: Record<string, number> = {
  "30m": 1800,
  "1h": 3600,
  "4h": 14400,
  "1d": 86400,
  "1w": 604800,
};

function epoch(t: string | number): number {
  return typeof t === "number" ? t : Date.parse(t) / 1000;
}

export function cachedChartFresh(
  tf: string,
  asOfMs: number,
  data: { time: string | number }[],
  nowMs: number,
): boolean {
  const secs = TF_SECS[tf] ?? 86400;
  const periodStart = Math.floor(nowMs / 1000 / secs) * secs;
  const subStart = Math.floor(nowMs / 1000 / 1800) * 1800;
  if (asOfMs / 1000 < Math.max(periodStart, subStart)) return false;
  if (data.length === 0) return false;
  const last = epoch(data[data.length - 1]?.time ?? 0);
  if (last !== periodStart) return false;
  if (data.length > 1) {
    const prev = epoch(data[data.length - 2]?.time ?? 0);
    if (last - prev > secs * 1.5) return false;
  }
  return true;
}
