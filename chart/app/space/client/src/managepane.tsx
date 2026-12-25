// Manage hub (Tony Dec 25 2026, Option A): the ellipsis opens
// a short hub index; each app area is its own sub-pane inside
// the same dialog shell, back chevron returns to the hub, X /
// backdrop closes from anywhere, reopening always lands on the
// hub. Refresh stays a direct one-tap action row (an action,
// not an area). App owns pane state, queries and handlers; this
// component only renders what it is given. Hosted (no TPT link)
// passes null Setups/Chart-data pieces and the hub omits those
// rows. Bottom bar and Indicators are untouched by this pane.
import type { ReactNode, RefObject } from "react";
import { TrashIcon } from "./controls";
import { DEBUG_LOG_ACTIVE } from "./debugpanel";

export type ManagePaneId =
  | "hub"
  | "watchlist"
  | "setups"
  | "drawings"
  | "data"
  | "tools";

export interface ManagePaneDrawing {
  id: number;
  type: string;
  aPrice: number;
  bPrice: number | null;
}

const rowClass =
  "flex min-h-11 w-full items-center gap-2.5 rounded-xl bg-[#1e222d] px-3 text-left text-sm text-[#d1d4dc] transition-colors hover:bg-[#2a2e39] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]";

function Chevron() {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 24 24"
      aria-hidden="true"
      className="shrink-0 text-[#787b86]"
    >
      <path
        d="M9 5l7 7-7 7"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function HubRow({
  label,
  summary,
  onOpen,
  children,
}: {
  label: string;
  summary?: ReactNode;
  onOpen: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onOpen}
      className={rowClass}
    >
      {children}
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {summary}
      <Chevron />
    </button>
  );
}

export function ManagePane({
  label,
  hubTitle,
  pane,
  onPaneChange,
  setupsSummary,
  setupsPane,
  dataSummary,
  chartDataPane,
  watchlistPane,
  scrollRef,
  onClose,
  onRefreshChart,
  onRefetchTpt,
  chartFetching,
  tptFetching,
  stale,
  asOfLabel,
  symbol,
  drawingCount,
  drawings,
  fmtPrice,
  precision,
  onRemoveAll,
  debugOn,
  onToggleDebugLog,
  watchlistCount,
}: {
  label: string;
  hubTitle: string;
  pane: ManagePaneId;
  onPaneChange: (pane: ManagePaneId) => void;
  setupsSummary: ReactNode;
  setupsPane: ReactNode;
  dataSummary: ReactNode;
  chartDataPane: ReactNode;
  watchlistPane: ReactNode;
  scrollRef: RefObject<HTMLDivElement | null>;
  onClose: () => void;
  onRefreshChart: () => void;
  onRefetchTpt: () => void;
  chartFetching: boolean;
  tptFetching: boolean;
  stale: boolean | undefined;
  asOfLabel: string | null;
  symbol: string;
  drawingCount: number;
  drawings: ManagePaneDrawing[] | undefined;
  fmtPrice: (price: number, precision: number) => string;
  precision: number;
  onRemoveAll: () => void;
  debugOn: boolean;
  onToggleDebugLog: (on: boolean) => void;
  watchlistCount: number;
}) {
  const title =
    pane === "hub"
      ? hubTitle
      : pane === "watchlist"
        ? "Watchlist"
        : pane === "setups"
          ? "Setups"
          : pane === "drawings"
            ? `Drawings · ${symbol}`
            : pane === "data"
              ? "Chart data & sync"
              : "Tools";
  return (
    <div
      className="fixed inset-0 z-[100] flex items-end justify-center bg-black/60 px-2 pb-safe-offset-16 pt-2 sm:items-center sm:pb-6 sm:pt-6"
      onClick={() => onClose()}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={pane === "hub" ? label : title}
        className="flex max-h-[78dvh] w-[min(560px,100%)] flex-col rounded-2xl border border-[#2a2e39] bg-[#131722] shadow-2xl sm:max-h-[86dvh]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-1 border-b border-[#1e222d] px-2 py-2">
          {pane !== "hub" && (
            <button
              type="button"
              aria-label={`Back to ${hubTitle}`}
              onClick={() => onPaneChange("hub")}
              className="flex h-9 w-9 min-h-0 shrink-0 items-center justify-center rounded-lg text-[#00e676] transition-colors hover:bg-[#1e222d] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
            >
              <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
                <path
                  d="M15 5l-7 7 7 7"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.4"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </button>
          )}
          <div
            className={`min-w-0 flex-1 text-[15px] font-bold leading-tight text-white ${
              pane === "hub" ? "px-1.5" : ""
            }`}
          >
            {title}
          </div>
          <button
            type="button"
            aria-label="Close manage pane"
            onClick={() => onClose()}
            className="flex h-9 w-9 min-h-0 shrink-0 items-center justify-center rounded-lg text-[#b2b5be] transition-colors hover:bg-[#1e222d] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M5 5l14 14M19 5L5 19" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
            </svg>
          </button>
        </div>
        {/* overflow-anchor none + per-pane scroll reset in App:
            cards expand as their queries land, and scroll
            anchoring otherwise drags the pane down past the
            top rows (Dec 21 2026). */}
        <div
          ref={scrollRef}
          className="min-h-0 flex-1 overflow-y-auto px-3.5 py-3 [overflow-anchor:none]"
        >
          {pane === "hub" && (
            <div className="flex flex-col gap-1.5">
              <HubRow
                label="Watchlist"
                summary={
                  <span className="shrink-0 text-[12px] text-[#787b86]">
                    {watchlistCount}
                  </span>
                }
                onOpen={() => onPaneChange("watchlist")}
              >
                <svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#f5c518]">
                  <path d="M12 2.5l2.9 6 6.6.9-4.8 4.6 1.2 6.5L12 17.4l-5.9 3.1 1.2-6.5L2.5 9.4l6.6-.9z" fill="currentColor" />
                </svg>
              </HubRow>

              {setupsPane !== null && (
                <HubRow
                  label="Setups"
                  summary={setupsSummary}
                  onOpen={() => onPaneChange("setups")}
                >
                  <svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#b2b5be]">
                    <circle cx="12" cy="12" r="8.5" fill="none" stroke="currentColor" strokeWidth="2" />
                    <circle cx="12" cy="12" r="2.6" fill="currentColor" />
                  </svg>
                </HubRow>
              )}

              <HubRow
                label={`Drawings · ${symbol}`}
                summary={
                  <span className="shrink-0 text-[12px] text-[#787b86]">
                    {drawingCount}
                  </span>
                }
                onOpen={() => onPaneChange("drawings")}
              >
                <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#b2b5be]">
                  <path
                    d="M4 20l1.2-4.2L16.5 4.5a2.1 2.1 0 0 1 3 3L8.2 18.8z"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinejoin="round"
                  />
                </svg>
              </HubRow>

              <button
                type="button"
                aria-label="Refresh chart"
                onClick={() => {
                  onRefreshChart();
                  onRefetchTpt();
                }}
                className={rowClass}
              >
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 24 24"
                  aria-hidden="true"
                  className={`shrink-0 ${
                    chartFetching || tptFetching
                      ? "animate-spin text-[#00e676]"
                      : ""
                  }`}
                >
                  <path d="M20 12a8 8 0 1 1-2.34-5.66M20 4v4h-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
                <span className="min-w-0 flex-1 truncate">Refresh chart</span>
                <span className="shrink-0 text-[12px] text-[#787b86]">
                  {stale
                    ? "stale"
                    : asOfLabel
                      ? `as of ${asOfLabel}`
                      : ""}
                </span>
              </button>

              {chartDataPane !== null && (
                <HubRow
                  label="Chart data & sync"
                  summary={dataSummary}
                  onOpen={() => onPaneChange("data")}
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#b2b5be]">
                    <rect x="4" y="4" width="7" height="7" rx="1.5" fill="none" stroke="currentColor" strokeWidth="2" />
                    <rect x="13" y="4" width="7" height="7" rx="1.5" fill="none" stroke="currentColor" strokeWidth="2" />
                    <rect x="4" y="13" width="7" height="7" rx="1.5" fill="none" stroke="currentColor" strokeWidth="2" />
                    <rect x="13" y="13" width="7" height="7" rx="1.5" fill="none" stroke="currentColor" strokeWidth="2" />
                  </svg>
                </HubRow>
              )}

              <HubRow label="Tools" onOpen={() => onPaneChange("tools")}>
                <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#b2b5be]">
                  <circle cx="12" cy="12" r="3.2" fill="none" stroke="currentColor" strokeWidth="2" />
                  <path
                    d="M12 2.8v3M12 18.2v3M2.8 12h3M18.2 12h3M5.5 5.5l2.1 2.1M16.4 16.4l2.1 2.1M18.5 5.5l-2.1 2.1M7.6 16.4l-2.1 2.1"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                  />
                </svg>
              </HubRow>
            </div>
          )}

          {pane === "watchlist" && watchlistPane}
          {pane === "setups" && setupsPane}

          {pane === "drawings" && (
            <div className="rounded-xl bg-[#1e222d] px-3 py-2.5">
              <div className="flex items-center gap-2">
                <span className="flex-1 text-sm text-[#d1d4dc]">
                  Drawings · {symbol}
                </span>
                <span className="text-[12px] text-[#787b86]">
                  {drawingCount}
                </span>
              </div>
              {(drawings?.length ?? 0) === 0 ? (
                <p className="mt-1 text-[13px] text-[#787b86]">
                  No drawings on this ticker.
                </p>
              ) : (
                <ul className="mt-1 flex flex-col gap-0.5">
                  {(drawings ?? []).map((d) => (
                    <li
                      key={d.id}
                      className="flex items-baseline gap-2 text-[13px] leading-snug text-[#b2b5be]"
                    >
                      <span className="shrink-0 font-semibold text-[#d1d4dc]">
                        {d.type === "h" ? "Horizontal ray" : "Trend ray"}
                      </span>
                      <span className="min-w-0 truncate">
                        {fmtPrice(d.aPrice, precision)}
                        {d.bPrice !== null
                          ? ` → ${fmtPrice(d.bPrice, precision)}`
                          : ""}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              {drawingCount > 0 && (
                <button
                  type="button"
                  aria-label={`Remove ${drawingCount} drawing${drawingCount === 1 ? "" : "s"}`}
                  onClick={onRemoveAll}
                  className="mt-2 flex min-h-11 w-full items-center gap-2.5 rounded-lg bg-[#131722] px-3 text-left text-sm text-[#ff8a80] transition-colors hover:bg-[#2a2e39] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
                >
                  <TrashIcon />
                  Remove {drawingCount} drawing
                  {drawingCount === 1 ? "" : "s"}
                </button>
              )}
            </div>
          )}

          {pane === "data" && chartDataPane}

          {pane === "tools" &&
            (DEBUG_LOG_ACTIVE ? (
              <label className="flex min-h-11 cursor-pointer items-center gap-2.5 rounded-xl bg-[#1e222d] px-3 text-sm text-[#d1d4dc]">
                <input
                  type="checkbox"
                  aria-label="Debug log"
                  className="h-[18px] w-[18px] min-h-0 min-w-0 shrink-0 accent-[#00e676]"
                  checked={debugOn}
                  onChange={(e) => onToggleDebugLog(e.target.checked)}
                />
                <span className="flex-1">Debug log</span>
                <span className="text-[12px] text-[#787b86]">
                  {debugOn ? "On" : "Off"}
                </span>
              </label>
            ) : (
              <p className="py-1 text-sm text-[#787b86]">
                No settings here yet.
              </p>
            ))}
        </div>
      </div>
    </div>
  );
}
