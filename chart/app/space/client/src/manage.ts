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
