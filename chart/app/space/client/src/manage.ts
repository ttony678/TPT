// Ellipsis management pane (Tony Dec 20 2026, read-only v1):
// pure grouping/label helpers for the TPT setup rows the server
// reads from the setup files (truth, not the chart's setup
// copies). The pane itself lives in App.tsx; Refresh, drawings
// list/clear, and the debug toggle ride below the setups there.

export interface TptSetupRow {
  id: string;
  symbol: string;
  chartSymbol: string | null;
  status: string;
  createdAt: string | null;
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

// TP distance from the entry reference, signed, one decimal
// (+2.9%). Null stays null: no invented percentage.
export function fmtTpPct(pct: number | null): string | null {
  if (pct === null || !Number.isFinite(pct)) return null;
  return `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%`;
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

// Automatic TPT setup overlay (Tony Dec 20 2026): the mirror rows
// carry entry/TP/SL/exit geometry (lib/setup_overlay.py, the one
// extractor) so active setups paint on the chart without a
// hand-saved chart copy. No size/margin/leverage/quantity/P&L
// field exists in this shape. Rows mirrored before the overlay
// contract have no overlay: Manage still lists them, the chart
// paints nothing for them, and the stale label covers why.
export interface TptOverlayAnchor {
  time: number; // epoch seconds
  price: number;
}

export interface TptOverlay {
  state: "live" | "watching";
  status: string;
  direction: string;
  timeframe: string | null;
  entryKind: string;
  entryPrice: number | null;
  entryLine: TptOverlayAnchor[] | null;
  bufferPct: number | null;
  tp: number | null;
  sl: number | null;
  exitPrice: number | null;
  exitLine: TptOverlayAnchor[] | null;
  exitTimeframe: string | null;
}

export interface TptOverlayRow extends TptSetupRow {
  overlay?: TptOverlay | null;
}

// Overlay rows for the open ticker, live first (setupsForTicker
// ordering), dropping rows with no geometry to paint.
export function overlayRowsForTicker<T extends TptOverlayRow>(
  setups: T[],
  symbol: string,
): (T & { overlay: TptOverlay })[] {
  return setupsForTicker(setups, symbol).filter(
    (s): s is T & { overlay: TptOverlay } => s.overlay != null,
  );
}

// Watching/retry badge text; live returns null (the solid
// direction ray means live, no badge, Tony Dec 20 2026) unless
// the entry price is missing, when the badge is the only live
// signal left. Never carries P&L or quantity.
export function overlayBadgeText(overlay: TptOverlay): string | null {
  const dir = overlay.direction.toUpperCase();
  const tf = overlay.timeframe ? ` ${overlay.timeframe}` : "";
  if (overlay.state === "live") {
    return overlay.entryPrice === null ? `LIVE ${dir}${tf}` : null;
  }
  const kind = overlay.status === "trigger_retry" ? "RETRY" : "WATCHING";
  return `👁 ${kind} ${dir}${tf}`;
}

// Epoch -> fractional bar index, extrapolating outside the
// loaded window (an old anchor must not clamp and bend the ray;
// perf.ts fractionalIdx clamps for fill anchoring, a different
// job). Inside the window it interpolates between bar opens.
export function epochToLogical(epochs: number[], epoch: number): number {
  const n = epochs.length;
  if (n === 0) return 0;
  const first = epochs[0] ?? 0;
  const last = epochs[n - 1] ?? first;
  const headSpacing =
    n > 1 && (epochs[1] ?? first) > first ? (epochs[1] ?? first) - first : 3600;
  if (epoch <= first) return (epoch - first) / headSpacing;
  if (epoch >= last) {
    const prev = epochs[n - 2];
    const spacing = prev !== undefined && last > prev ? last - prev : headSpacing;
    return n - 1 + (epoch - last) / spacing;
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

// A chart-local live copy of an imported live setup (the old
// manual importLiveTrade path) must not double-paint entry/TP:
// same direction, same entry price, same TP means same trade.
export function isImportedLiveDuplicate(
  local: {
    status: string;
    direction: string;
    entryPrice: number | null;
    tp: number | null;
  },
  overlays: TptOverlay[],
): boolean {
  if (local.status !== "live") return false;
  return overlays.some(
    (o) =>
      o.state === "live" &&
      o.direction === local.direction &&
      o.entryPrice !== null &&
      o.entryPrice === local.entryPrice &&
      (o.tp ?? null) === (local.tp ?? null),
  );
}
