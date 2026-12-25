// Manage pane (Epic 6.9 split): ellipsis management pane markup
// moved verbatim from App.tsx. App owns manageOpen/picking state,
// the TPT link sections, queries and handlers; this component
// only renders what it is given.
import type { ReactNode, RefObject } from "react";
import { TrashIcon } from "./controls";
import { DEBUG_LOG_ACTIVE } from "./debugpanel";

export interface ManagePaneDrawing {
  id: number;
  type: string;
  aPrice: number;
  bPrice: number | null;
}

export function ManagePane({
  label,
  subtitle,
  setupsSection,
  chartDataCard,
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
  onOpenWatchlist,
}: {
  label: string;
  subtitle: ReactNode;
  setupsSection: ReactNode;
  chartDataCard: ReactNode;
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
  onOpenWatchlist: () => void;
}) {
  return (
    <div
      className="fixed inset-0 z-[100] flex items-end justify-center bg-black/60 px-2 pb-safe-offset-16 pt-2 sm:items-center sm:pb-6 sm:pt-6"
      onClick={() => onClose()}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={label}
        className="flex max-h-[78dvh] w-[min(560px,100%)] flex-col rounded-2xl border border-[#2a2e39] bg-[#131722] shadow-2xl sm:max-h-[86dvh]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2 border-b border-[#1e222d] px-3.5 py-2.5">
          <div className="min-w-0 flex-1">
            <div className="text-[15px] font-bold leading-tight text-white">
              Manage
            </div>
            {subtitle}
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
        {/* overflow-anchor none: the Tools/chart-data cards
            expand as their queries land, and scroll anchoring
            otherwise drags the pane down past the setups, so
            Manage opened showing LTC/Tools instead of the
            watching rows at the top (Dec 21 2026). */}
        <div
          ref={scrollRef}
          className="min-h-0 flex-1 overflow-y-auto px-3.5 py-3 [overflow-anchor:none]"
        >
          {/* Watchlist access lives in the ellipsis Manage pane
              (Tony Dec 25 2026): that is the settings menu he
              opens; the Indicators popover was the wrong home. */}
          <button
            type="button"
            aria-label="Watchlist"
            onClick={() => onOpenWatchlist()}
            className="flex min-h-11 w-full items-center gap-2.5 rounded-xl bg-[#1e222d] px-3 text-left text-sm text-[#d1d4dc] transition-colors hover:bg-[#2a2e39] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
          >
            <svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#f5c518]">
              <path d="M12 2.5l2.9 6 6.6.9-4.8 4.6 1.2 6.5L12 17.4l-5.9 3.1 1.2-6.5L2.5 9.4l6.6-.9z" fill="currentColor" />
            </svg>
            <span className="flex-1">Watchlist</span>
            <span className="text-[12px] text-[#787b86]">{watchlistCount}</span>
          </button>

          {setupsSection}

          <h2 className="mt-5 text-[13px] font-semibold text-[#787b86]">
            Tools
          </h2>
          <div className="mt-1.5 flex flex-col gap-1.5">
            <button
              type="button"
              aria-label="Refresh chart"
              onClick={() => {
                onRefreshChart();
                onRefetchTpt();
              }}
              className="flex min-h-11 w-full items-center gap-2.5 rounded-xl bg-[#1e222d] px-3 text-left text-sm text-[#d1d4dc] transition-colors hover:bg-[#2a2e39] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                aria-hidden="true"
                className={
                  chartFetching || tptFetching
                    ? "animate-spin text-[#00e676]"
                    : undefined
                }
              >
                <path d="M20 12a8 8 0 1 1-2.34-5.66M20 4v4h-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              <span className="flex-1">Refresh chart</span>
              <span className="text-[12px] text-[#787b86]">
                {stale
                  ? "stale"
                  : asOfLabel
                    ? `as of ${asOfLabel}`
                    : ""}
              </span>
            </button>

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

            {chartDataCard}

            {DEBUG_LOG_ACTIVE && (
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
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
