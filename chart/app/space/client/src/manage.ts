// Ellipsis management pane (Tony Dec 20 2026, read-only v1):
// pure grouping/label helpers for the TPT setup rows the server
// reads from the setup files (truth, not the chart's setup
// copies). The pane itself lives in App.tsx; Refresh, drawings
// list/clear, and the debug toggle ride below the setups there.
//
// Setup overlay import (ADR-0029, Dec 20 2026): mirror rows
// also carry numeric entry/TP/SL/exit geometry so active TPT
// setups paint on the chart automatically. The shape holds
// geometry only: no size, margin, leverage, quantity, or P&L
// field exists, so no renderer can paint them.

export interface TptOverlayAnchor {
  // Epoch seconds (UTC bar time of the anchor).
  time: number;
  price: number;
}

export interface TptOverlayLine {
  a: TptOverlayAnchor;
  b: TptOverlayAnchor;
}

export interface TptSetupOverlay {
  // Live only for in_trade; watching and trigger_retry paint
  // watching, with the file status preserved beside it.
  state: "live" | "watching";
  status: string;
  direction: "long" | "short";
  timeframe: string | null;
  entryKind:
    | "line"
    | "line_limit"
    | "limit"
    | "trigger_price"
    | "market"
    | null;
  // Fill price when live; resting/trigger price when watching
  // a price entry; null for a pure line trigger.
  entryPrice: number | null;
  // Exact fill epoch seconds when the setup file records one
  // (entry_time/filled_at/fill_time); null/absent when it does
  // not, which is every current TPT setup: the venue fill time
  // is read at detection but never persisted to the file.
  // Optional so a mirror imported before this field still
  // paints, anchored by the entry line instead.
  entryTime?: number | null;
  entryLine: TptOverlayLine | null;
  // Stored line-limit buffer percent (0 = legacy exact line);
  // null when the entry is not a line limit.
  lineLimitBufferPct: number | null;
  tp: number | null;
  sl: number | null;
  exitPrice: number | null;
  exitLine: TptOverlayLine | null;
  exitTimeframe: string | null;
}

export interface TptSetupRow {
  id: string;
  symbol: string;
  chartSymbol: string | null;
  status: string;
  createdAt: string | null;
  // Optional so a mirror imported before the overlay contract
  // still serves Manage; the chart paints nothing for those
  // rows and the stale label covers why.
  overlay?: TptSetupOverlay | null;
}

const STATUS_RANK: Record<string, number> = {
  in_trade: 0,
  trigger_retry: 1,
  watching: 2,
};

export function statusRank(status: string): number {
  return STATUS_RANK[status] ?? 3;
}

export function statusLabel(status: string): string {
  if (status === "in_trade") return "Live";
  if (status === "watching") return "Watching";
  if (status === "trigger_retry") return "Retry";
  return status.replaceAll("_", " ");
}

// Chart symbol vs TPT symbol: crypto matches verbatim
// (LTCUSDT); the CME favorite MES1! is TPT's MES, so a trailing
// continuous-contract "1!" is stripped on both sides.
function normSymbol(s: string): string {
  return s.toUpperCase().replace(/1!$/, "");
}

export function setupMatchesTicker(
  setup: Pick<TptSetupRow, "symbol" | "chartSymbol">,
  symbol: string,
): boolean {
  const want = normSymbol(symbol);
  return (
    normSymbol(setup.symbol) === want ||
    (setup.chartSymbol !== null && normSymbol(setup.chartSymbol) === want)
  );
}

export function setupTicker(
  setup: Pick<TptSetupRow, "symbol" | "chartSymbol">,
): string {
  return setup.chartSymbol ?? setup.symbol;
}

function byStatusThenNewest<T extends TptSetupRow>(a: T, b: T): number {
  const rank = statusRank(a.status) - statusRank(b.status);
  if (rank !== 0) return rank;
  return (b.createdAt ?? "").localeCompare(a.createdAt ?? "");
}

export function setupsForTicker<T extends TptSetupRow>(
  setups: T[],
  symbol: string,
): T[] {
  return setups
    .filter((s) => setupMatchesTicker(s, symbol))
    .sort(byStatusThenNewest);
}

export interface SetupGroup<T extends TptSetupRow> {
  ticker: string;
  setups: T[];
}

// All setups grouped by ticker (current ticker first, then
// alphabetical), live before retry before watching inside each
// group, newest first within a status.
export function groupSetups<T extends TptSetupRow>(
  setups: T[],
  currentSymbol: string,
): SetupGroup<T>[] {
  const groups = new Map<string, T[]>();
  for (const s of setups) {
    const ticker = setupTicker(s);
    const list = groups.get(ticker);
    if (list) list.push(s);
    else groups.set(ticker, [s]);
  }
  return [...groups.entries()]
    .map(([ticker, list]) => ({ ticker, setups: list.sort(byStatusThenNewest) }))
    .sort((a, b) => {
      const aCur = normSymbol(a.ticker) === normSymbol(currentSymbol) ? 0 : 1;
      const bCur = normSymbol(b.ticker) === normSymbol(currentSymbol) ? 0 : 1;
      if (aCur !== bCur) return aCur - bCur;
      return a.ticker.localeCompare(b.ticker);
    });
}

// Rows that paint on this ticker's chart: matching symbol and
// carrying overlay geometry (a pre-contract mirror row paints
// nothing). Live first, then retry, then watching, newest
// first inside a status, same order as the pane list.
export function overlaySetupsForTicker<T extends TptSetupRow>(
  setups: T[],
  symbol: string,
): (T & { overlay: TptSetupOverlay })[] {
  return setupsForTicker(setups, symbol).filter(
    (s): s is T & { overlay: TptSetupOverlay } => s.overlay != null,
  );
}

// No double-paint (ADR-0029; watching added Dec 22 2026,
// duplicate XRP WATCHING SHORT pills + SL twice): a
// chart-local copy matching an imported setup in the same
// state (live/watching; trigger_retry paints watching) on
// direction + entry/trigger price + TP + SL is the same
// setup hand-saved; the imported overlay paints and the
// local copy is suppressed (never deleted). A watching
// local copy has no entry price, so its horizontal
// drawing's price is the trigger price; a trend drawing
// carries no single price and never matches this way.
// Exact match only: a local copy edited away from the file
// paints beside the imported one, visibly, rather than
// being silently hidden.
export interface LocalSetupCopy {
  status: string;
  direction: string;
  entryPrice: number | null;
  tp: number | null;
  sl: number | null;
  // Price of the setup's horizontal drawing, null for a
  // trend drawing.
  drawingPrice: number | null;
}

export function isDuplicateLocalSetup(
  local: LocalSetupCopy,
  imported: readonly { overlay: TptSetupOverlay }[],
): boolean {
  const state =
    local.status === "live"
      ? "live"
      : local.status === "watching"
        ? "watching"
        : null;
  if (state === null) return false;
  const price =
    state === "live"
      ? local.entryPrice
      : (local.entryPrice ?? local.drawingPrice);
  if (price === null) return false;
  return imported.some(
    ({ overlay }) =>
      overlay.state === state &&
      overlay.direction === local.direction &&
      overlay.entryPrice === price &&
      overlay.tp === local.tp &&
      overlay.sl === local.sl,
  );
}

// Entry-line anchor (Tony Dec 22 2026, looking at the LTC
// live long: "Can we also anchor our entry lines to the
// right candle?"). The live entry horizontal is a ray that
// starts at its candle, never a line spanning the pane from
// the left edge, and TP/SL (and a price exit) start at the
// same x. Anchor hierarchy, best data first: the exact fill
// time when known; else the setup entry line's initial
// anchor candle; else a caller-supplied fallback candle (a
// local setup's drawing anchor, or the matching local
// horizontal ray's anchor for a price-only TPT entry). No
// anchor at all returns null and the caller keeps the
// left-edge span: an exact fill point is never invented
// from order-check or created timestamps. Pure so local
// setups and the TPT overlay share one rule.
export interface EntryAnchorInput {
  entryTime?: number | null;
  entryLine?: TptOverlayLine | null;
  fallbackEpoch?: number | null;
}

function positiveEpoch(v: number | null | undefined): number | null {
  return v !== null && v !== undefined && Number.isFinite(v) && v > 0
    ? v
    : null;
}

export function entryAnchorEpoch(input: EntryAnchorInput): number | null {
  return (
    positiveEpoch(input.entryTime) ??
    positiveEpoch(input.entryLine?.a.time) ??
    positiveEpoch(input.fallbackEpoch)
  );
}

// Anchor x clamped into the plot for the entry/TP/SL ray
// start: an anchor scrolled off the left edge starts at 0
// (the ray began before the visible window, so it spans
// what is visible), an anchor past the price axis caps at
// the axis instead of painting backward across the pane,
// and no anchor (null) keeps the left-edge span.
export function entryStartX(
  anchorX: number | null,
  plotRight: number,
): number {
  if (anchorX === null || !Number.isFinite(anchorX)) return 0;
  return Math.max(0, Math.min(anchorX, plotRight));
}

const TIMEFRAME_SECONDS: Record<string, number> = {
  "30m": 30 * 60,
  "1h": 60 * 60,
  "4h": 4 * 60 * 60,
  "1d": 24 * 60 * 60,
  "1w": 7 * 24 * 60 * 60,
};

export function timeframeSeconds(tf: string | null): number {
  return (tf !== null && TIMEFRAME_SECONDS[tf]) || 24 * 60 * 60;
}

// Fractional logical index for an epoch, extrapolating outside
// the loaded window instead of clamping to its edge: anchors
// paint by epoch (log-price vs time), so a line anchored
// before the first loaded bar still crosses the pane at the
// right slope on every timeframe. The last bar is the
// reference; the timeframe duration is the bar step.
export function epochLogical(
  epochs: readonly number[],
  epoch: number,
  tf: string | null,
): number | null {
  const n = epochs.length;
  if (n === 0) return null;
  const last = epochs[n - 1];
  if (last === undefined) return null;
  return n - 1 + (epoch - last) / timeframeSeconds(tf);
}

// Epoch at a fractional logical index (inverse of
// epochLogical), for pricing a line at the pane's right edge.
export function logicalEpoch(
  epochs: readonly number[],
  logical: number,
  tf: string | null,
): number | null {
  const n = epochs.length;
  if (n === 0) return null;
  const last = epochs[n - 1];
  if (last === undefined) return null;
  return last + (logical - (n - 1)) * timeframeSeconds(tf);
}

// Log-price line value at an epoch, interpolated between the
// anchors and extrapolated past them (the ray never stops at
// anchor 2). A degenerate same-time pair prices flat at a.
export function linePriceAtEpoch(
  line: TptOverlayLine,
  epoch: number,
  factor = 1,
): number {
  const { a, b } = line;
  if (b.time === a.time) return a.price * factor;
  const slope = (Math.log(b.price) - Math.log(a.price)) / (b.time - a.time);
  return a.price * factor * Math.exp(slope * (epoch - a.time));
}

// Exit-line duplicate suppression (Tony Dec 20 2026: "Still
// not loving it" after the longer-dash exit ray): the exit
// line IS the uptrend, so the computed trend candidate and
// any hand ray drawn on the same anchors paint the same
// geometry under it and the dashes read muddy over the
// duplicate. When an exit line paints, only a coincident
// computed candidate is suppressed; hand drawings are never
// suppressed (Tony Dec 21 2026). Coincidence is
// price agreement at both ends of the other line, log scale:
// within 0.3% at each end is the same line redrawn (anchor
// rounding, bar-index vs epoch mapping), anything wider is a
// genuinely different line and stays.
export const EXIT_LINE_COINCIDE_TOL = 0.003;

function pricesCoincide(a: number, b: number): boolean {
  return (
    a > 0 &&
    b > 0 &&
    Math.abs(Math.log(a / b)) <= EXIT_LINE_COINCIDE_TOL
  );
}

// Computed trend candidate (dataset indexes + anchor prices)
// vs a painted exit line (epoch anchors): price the exit
// line at the candidate's two anchor epochs.
export function computedLineCoincidesWithExit(
  candidate: { x1: number; y1: number; x2: number; y2: number },
  exitLine: TptOverlayLine,
  epochs: readonly number[],
  tf: string | null,
): boolean {
  if (candidate.x1 === candidate.x2) return false;
  const e1 = logicalEpoch(epochs, candidate.x1, tf);
  const e2 = logicalEpoch(epochs, candidate.x2, tf);
  if (e1 === null || e2 === null) return false;
  return (
    pricesCoincide(linePriceAtEpoch(exitLine, e1), candidate.y1) &&
    pricesCoincide(linePriceAtEpoch(exitLine, e2), candidate.y2)
  );
}

// TP distance from the entry reference, signed, one decimal
// max (+2.9%, +3% not +3.0%, zero unsigned; Tony Dec 21
// 2026). Null stays null: no invented percentage.
export function fmtTpPct(pct: number | null): string | null {
  if (pct === null || !Number.isFinite(pct)) return null;
  const rounded = Math.round(pct * 10) / 10;
  if (rounded === 0) return "0%";
  const text = Number.isInteger(rounded)
    ? String(Math.abs(rounded))
    : Math.abs(rounded).toFixed(1);
  return `${rounded > 0 ? "+" : "-"}${text}%`;
}

// Short PT date for created/expiry meta ("Jan 2", year added
// when it differs from the current year).
export function fmtSetupDate(
  iso: string | null,
  now: Date = new Date(),
): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const opts: Intl.DateTimeFormatOptions = {
    month: "short",
    day: "numeric",
    timeZone: "America/Los_Angeles",
  };
  const year = Number(
    d.toLocaleDateString("en-US", { year: "numeric", timeZone: "America/Los_Angeles" }),
  );
  const nowYear = Number(
    now.toLocaleDateString("en-US", { year: "numeric", timeZone: "America/Los_Angeles" }),
  );
  if (year !== nowYear) opts.year = "numeric";
  return d.toLocaleDateString("en-US", opts);
}

// Setup mirror freshness (ADR-0028): the Manage pane must never
// present a stale mirror as current. The monitor runs every
// 30 minutes and announces refresh_needed on change; a mirror
// older than 35 minutes therefore missed at least one cycle.
// Missing hash/generatedAt (a mirror imported before the
// freshness contract) is unknown, which is stale, never fresh.
// A direct files read is fresh by construction. Pure: the pane
// renders the label and auto-requests one sync from this.
export const MIRROR_STALE_AFTER_MS = 35 * 60 * 1000;

export interface MirrorFreshnessInput {
  source: "files" | "mirror" | "none";
  generatedAt: string | null;
  sourceHash: string | null;
}

export interface MirrorFreshness {
  stale: boolean;
  // Why stale, for the label; null when fresh.
  reason: "age" | "unknown" | "none" | null;
  // Short hash for display ("a1b2c3d4"), null when unknown.
  hashShort: string | null;
  // Age of the snapshot in ms, null when unknown/files.
  ageMs: number | null;
}

export function mirrorFreshness(
  input: MirrorFreshnessInput,
  now: Date = new Date(),
): MirrorFreshness {
  const hashShort = input.sourceHash
    ? input.sourceHash.slice(0, 8)
    : null;
  if (input.source === "files") {
    return { stale: false, reason: null, hashShort, ageMs: null };
  }
  if (input.source === "none") {
    return { stale: true, reason: "none", hashShort, ageMs: null };
  }
  const generatedMs = input.generatedAt
    ? new Date(input.generatedAt).getTime()
    : Number.NaN;
  if (!input.sourceHash || Number.isNaN(generatedMs)) {
    return { stale: true, reason: "unknown", hashShort, ageMs: null };
  }
  const ageMs = now.getTime() - generatedMs;
  // A generatedAt in the future (clock skew between VM and
  // phone) is not stale; only age past the threshold is.
  if (ageMs > MIRROR_STALE_AFTER_MS) {
    return { stale: true, reason: "age", hashShort, ageMs };
  }
  return { stale: false, reason: null, hashShort, ageMs };
}

// One-line freshness label for the pane header, e.g.
// "mirrored 9:31 PM · a1b2c3d4" or "STALE mirrored 8:01 PM ·
// a1b2c3d4" or "STALE mirrored (unknown age)". The STALE word
// leads so it cannot be missed at a glance; the hash lets Tony
// and the agent confirm they are looking at the same snapshot.
export function mirrorFreshnessLabel(
  input: MirrorFreshnessInput & { asOf: string },
  now: Date = new Date(),
): string {
  const fresh = mirrorFreshness(input, now);
  const time = new Date(input.generatedAt ?? input.asOf);
  const timeLabel = Number.isNaN(time.getTime())
    ? null
    : time.toLocaleTimeString([], {
        hour: "numeric",
        minute: "2-digit",
      });
  const hash = fresh.hashShort ? ` · ${fresh.hashShort}` : "";
  if (input.source === "files") {
    return `as of ${timeLabel ?? "now"}${hash}`;
  }
  if (!fresh.stale) {
    return `mirrored ${timeLabel ?? ""}${hash}`.trim();
  }
  if (fresh.reason === "unknown") {
    return `STALE mirrored (unknown age)${hash}`;
  }
  return `STALE mirrored ${timeLabel ?? ""}${hash}`.trim();
}

// Setup badge placement (Tony Dec 22 2026): the WATCHING
// pill's right edge sticks immediately left of the setup's
// initial anchor, so the pill reads as attached to where the
// line starts instead of floating at the price axis. Clamped
// inside the plot: too few bars left of the anchor presses
// the pill right toward the price axis (left edge pinned at
// 4px, right edge past the anchor); an anchor at/past the
// right edge caps the pill 2px clear of the price axis, so
// it never overflows into it. Same clamp as core setupBadge;
// App.tsx passes the anchor point, core parity uncommitted.
export function setupBadgeX(
  anchorX: number,
  badgeW: number,
  plotRight: number,
): number {
  return Math.max(4, Math.min(anchorX - badgeW, plotRight - badgeW - 2));
}

// Manage hub Setups row summary (Tony Dec 25 2026, Option A
// hub): live/watching counts answer the glance without opening
// the Setups pane. Retry is named when present so a stuck
// trigger never hides inside "watching". Unknown statuses count
// as watching (they are not live), matching the overlay paint.
export interface SetupsSummary {
  live: number;
  watching: number;
  retry: number;
  label: string;
}

export function setupsSummary(
  setups: readonly Pick<TptSetupRow, "status">[],
): SetupsSummary {
  let live = 0;
  let watching = 0;
  let retry = 0;
  for (const s of setups) {
    if (s.status === "in_trade") live++;
    else if (s.status === "trigger_retry") retry++;
    else watching++;
  }
  const parts = [`${live} live`, `${watching} watching`];
  if (retry > 0) parts.push(`${retry} retry`);
  return { live, watching, retry, label: parts.join(" · ") };
}
