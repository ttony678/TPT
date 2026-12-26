// Live tick decisions, pure so the 1s merge unit-tests like
// cursor.ts/pick.ts. App.tsx owns the chart and applies these.
//
// Contract (Tony, Dec 20 2026): candles refresh every 1s but
// efficiently, only the minimal data needed. The full dataset
// (180 bars + 100 30m sub-bars + FVG/trends/opens) cannot change
// inside a period (computed lines decide on closed candles), so
// it refetches on open / symbol / TF / manual refresh / bar close
// only. The 1s tick is core live_tick(): Bitunix last price only,
// merged into the forming candle's close/high/low in place; once
// per 30m close it reconciles with the single latest closed 30m
// bar so high/low stay exact, not just tick-sampled. The tick
// pauses while the page is hidden/backgrounded and backs off
// exponentially on errors (tickDelayMs) instead of hammering a
// failing endpoint every second.

export type LiveTimeframe = "30m" | "1h" | "4h" | "1d" | "1w";

// 1s tick cadence; on consecutive failures the delay doubles
// (2s, 4s, 8s, 16s) capped at 30s, and a success resets it to
// 1s (TanStack fetchFailureCount resets on success). Cap matches
// the stale-chart retry cadence: a down endpoint gets probed
// twice a minute, not once a second.
export const LIVE_TICK_MS = 1_000;
export const LIVE_TICK_MAX_BACKOFF_MS = 30_000;

export function tickDelayMs(consecutiveFailures: number): number {
  if (!Number.isFinite(consecutiveFailures) || consecutiveFailures <= 0) {
    return LIVE_TICK_MS;
  }
  return Math.min(
    LIVE_TICK_MS * 2 ** Math.floor(consecutiveFailures),
    LIVE_TICK_MAX_BACKOFF_MS,
  );
}

// Full-chart retry cadence (Tony Dec 20 2026 screenshot): a
// refused dataset fetch (Bitunix 403) used to dead-end in a
// full-screen Retry over the painted chart. Now the chart
// stays up under a banner and the fetch retries on its own,
// backing off 15s -> 30s -> 60s -> 120s cap so a refusing
// endpoint is probed gently, not hammered; a success resets
// the count (TanStack fetchFailureCount). The stale-cache
// serve keeps its flat 30s poll in App.tsx: that path is a
// success carrying stale data, not a failure.
export const CHART_RETRY_BASE_MS = 15_000;
export const CHART_RETRY_MAX_MS = 120_000;

export function chartRetryDelayMs(consecutiveFailures: number): number {
  const failures = Number.isFinite(consecutiveFailures)
    ? Math.max(1, Math.floor(consecutiveFailures))
    : 1;
  return Math.min(
    CHART_RETRY_BASE_MS * 2 ** (failures - 1),
    CHART_RETRY_MAX_MS,
  );
}

// Mirror of core with_live()/closed_count() period lengths. The
// weekly period is epoch-aligned (Thursday) in core, even though
// Bitunix weekly bars start Monday; periodStart must match core
// or rollover detection would fight the dataset's live candle.
export const TF_SECS: Record<LiveTimeframe, number> = {
  "30m": 1800,
  "1h": 3600,
  "4h": 14400,
  "1d": 86400,
  "1w": 604800,
};

export function periodStart(tf: LiveTimeframe, nowEpoch: number): number {
  const secs = TF_SECS[tf];
  return Math.floor(nowEpoch / secs) * secs;
}

export function msUntilNextPeriod(tf: LiveTimeframe, nowMs: number): number {
  const secs = TF_SECS[tf];
  return (periodStart(tf, nowMs / 1000) + secs) * 1000 - nowMs;
}

// Dataset freshness horizon: the live candle's high/low
// aggregate closed 30m bars, so a payload fetched before the
// latest 30m close can miss extremes that printed while the
// page was closed/backgrounded (Tony Dec 26 2026 LTC 1d tail).
// The client cache goes stale at the next 30m boundary (or
// bar close, whichever first), mirroring server cache
// freshness in chartcache.ts / core _cached_fresh.
export function msUntilDatasetStale(tf: LiveTimeframe, nowMs: number): number {
  const subMs = 1_800_000;
  return Math.min(msUntilNextPeriod(tf, nowMs), subMs - (nowMs % subMs));
}

// Candle-close countdown (Tony Dec 20 2026, TradingView
// style; core render() candleCountdownText, same name/shape
// as the template): time left in the forming bar from the
// same epoch-aligned period math the dataset rollover uses,
// so the timer hits zero when the bar actually closes.
// HH:MM:SS under a day, with a day count in front for the
// weekly bar ("3d 04:12:33"). Ceil to the next second so it
// never reads 00:00:00 while the bar is still forming.
// App.tsx paints it as the second line of the current-price
// label inside the price axis (Tony Dec 20 2026 screenshot,
// superseding the chip above the time axis), on its own
// 500ms clock so it keeps counting while the tick backs off.
export const COUNTDOWN_TICK_MS = 500;

export function candleCountdownText(
  tf: LiveTimeframe,
  nowMs: number,
): string {
  const secs = TF_SECS[tf];
  const now = nowMs / 1000;
  let left = Math.ceil((Math.floor(now / secs) + 1) * secs - now);
  if (left < 0) left = 0;
  const d = Math.floor(left / 86400);
  const h = Math.floor((left % 86400) / 3600);
  const m = Math.floor((left % 3600) / 60);
  const ss = left % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d > 0 ? `${d}d ` : ""}${pad(h)}:${pad(m)}:${pad(ss)}`;
}

export interface LiveCandleLike {
  epoch: number;
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface SubBarLike {
  epoch: number;
  high: number;
  low: number;
}

export type TickDecision =
  | { kind: "merge"; high: number; low: number; close: number }
  | { kind: "rollover" }
  | { kind: "skip" };

// Merge one tick into the forming candle. A live candle from an
// earlier period means the bar closed: never write the new price
// into the closed candle, ask for the full dataset instead (new
// closed bar moves FVG/trends/opens and rolls the live candle).
// A live candle ahead of the current period (clock skew) skips.
export function applyTick(
  live: LiveCandleLike,
  tf: LiveTimeframe,
  nowEpoch: number,
  price: number,
  sub: SubBarLike | null,
): TickDecision {
  if (!Number.isFinite(price) || price <= 0) return { kind: "skip" };
  const start = periodStart(tf, nowEpoch);
  if (live.epoch < start) return { kind: "rollover" };
  if (live.epoch > start) return { kind: "skip" };
  let high = Math.max(live.high, price);
  let low = Math.min(live.low, price);
  // Reconcile bar counts only inside this live period; the 30m
  // bar that just closed a 30m chart belongs to the prior period.
  if (sub && sub.epoch >= live.epoch && sub.epoch < live.epoch + TF_SECS[tf]) {
    high = Math.max(high, sub.high);
    low = Math.min(low, sub.low);
  }
  return { kind: "merge", high, low, close: price };
}

// A fresh full payload can still be missing the just-closed bar
// when the boundary fetch races Bitunix publishing it: with_live
// then synthesizes the new live candle over a gap. Retry the full
// fetch until contiguous instead of waiting for the next close.
// Weekly normal gap is 10d (Monday bar -> Thursday live start),
// a missing week is 17d, so 1.5 periods separates both.
export function needsFullRetry(
  epochs: number[],
  tf: LiveTimeframe,
  nowEpoch: number,
): boolean {
  const last = epochs[epochs.length - 1];
  if (last === undefined) return false;
  if (last < periodStart(tf, nowEpoch)) return true;
  const prev = epochs[epochs.length - 2];
  return prev !== undefined && last - prev > TF_SECS[tf] * 1.5;
}
