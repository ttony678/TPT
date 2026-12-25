// Watchlist UI component (Epic 4 W2-W6, Dec 25 2026): reused
// by the ticker pane (empty-query section) and the desktop
// panel. Rows: symbol, price (W4), star/remove, tap loads.
// Edit mode (W3): drag handle, live reorder, remove (x).
// Sort (W5): cycles Saved/A-Z/Z-A, view-only.
import { useCallback, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import {
  type SortMode,
  nextSortMode,
  sortSymbols,
  moveItem,
  formatWatchlistPrice,
} from "./watchlist";

export interface WatchlistProps {
  symbols: string[];
  prices?: Record<string, number | null>;
  currentSymbol: string;
  onChoose: (symbol: string) => void;
  onRemove: (symbol: string) => void;
  onMove: (symbol: string, toIndex: number) => void;
  // Show prices column (W4), enabled when prices data exists.
  showPrices?: boolean;
}

// Star icon (filled = in watchlist).
export function StarIcon({ filled, size = 13 }: { filled: boolean; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M12 2.5l2.9 6 6.6.9-4.8 4.6 1.2 6.5L12 17.4l-5.9 3.1 1.2-6.5L2.5 9.4l6.6-.9z"
        fill={filled ? "currentColor" : "none"}
        stroke="currentColor"
        strokeWidth={filled ? 0 : 1.6}
      />
    </svg>
  );
}

export function Watchlist({
  symbols,
  prices,
  currentSymbol,
  onChoose,
  onRemove,
  onMove,
  showPrices,
}: WatchlistProps) {
  const [editing, setEditing] = useState(false);
  const [sortMode, setSortMode] = useState<SortMode>("saved");

  // W3 drag state.
  const [dragIdx, setDragIdx] = useState<number | null>(null);
  const [dragOverIdx, setDragOverIdx] = useState<number | null>(null);
  const dragPointerId = useRef<number | null>(null);
  const dragStartY = useRef(0);
  const rowRefs = useRef<(HTMLDivElement | null)[]>([]);

  // Sort disables edit (W5).
  const sorted = sortMode !== "saved";
  const displaySymbols = sortSymbols(symbols, sortMode);

  // Drag preview list during reorder.
  const previewSymbols =
    dragIdx !== null && dragOverIdx !== null && dragIdx !== dragOverIdx
      ? moveItem(displaySymbols, dragIdx, dragOverIdx)
      : displaySymbols;

  const handleDragStart = useCallback(
    (e: ReactPointerEvent<HTMLElement>, idx: number) => {
      if (sorted || !editing) return;
      e.preventDefault();
      e.stopPropagation();
      dragPointerId.current = e.pointerId;
      dragStartY.current = e.clientY;
      setDragIdx(idx);
      setDragOverIdx(idx);
      try {
        (e.target as HTMLElement).setPointerCapture(e.pointerId);
      } catch { /* best effort */ }
    },
    [sorted, editing],
  );

  const handleDragMove = useCallback(
    (e: ReactPointerEvent<HTMLElement>) => {
      if (dragPointerId.current === null || e.pointerId !== dragPointerId.current) return;
      // Find which row the pointer is over by checking refs.
      const y = e.clientY;
      let closest = dragIdx ?? 0;
      let minDist = Infinity;
      for (let i = 0; i < rowRefs.current.length; i++) {
        const el = rowRefs.current[i];
        if (!el) continue;
        const rect = el.getBoundingClientRect();
        const mid = rect.top + rect.height / 2;
        const dist = Math.abs(y - mid);
        if (dist < minDist) {
          minDist = dist;
          closest = i;
        }
      }
      setDragOverIdx(closest);
    },
    [dragIdx],
  );

  const handleDragEnd = useCallback(
    (e: ReactPointerEvent<HTMLElement>) => {
      if (dragPointerId.current === null || e.pointerId !== dragPointerId.current) return;
      dragPointerId.current = null;
      if (dragIdx !== null && dragOverIdx !== null && dragIdx !== dragOverIdx) {
        const sym = displaySymbols[dragIdx];
        if (sym) onMove(sym, dragOverIdx);
      }
      setDragIdx(null);
      setDragOverIdx(null);
    },
    [dragIdx, dragOverIdx, displaySymbols, onMove],
  );

  const sortLabel =
    sortMode === "saved" ? "Saved" : sortMode === "az" ? "A-Z" : "Z-A";

  return (
    <div>
      {/* Header: title + controls */}
      <div className="mb-1 flex items-center justify-between px-1">
        <span className="text-[13px] font-semibold text-[#787b86]">
          Watchlist
        </span>
        <div className="flex items-center gap-2">
          {/* Sort control (W5) */}
          <button
            type="button"
            aria-label={`Sort: ${sortLabel}`}
            title={`Sort: ${sortLabel}${sorted ? " (edit disabled)" : ""}`}
            onClick={() => setSortMode(nextSortMode(sortMode))}
            className="rounded px-1.5 py-0.5 text-[11px] font-semibold text-[#787b86] transition-colors hover:bg-[#1e222d] hover:text-white"
          >
            {sortLabel}
          </button>
          {/* Edit toggle (W3) */}
          <button
            type="button"
            aria-label={editing ? "Done editing" : "Edit watchlist"}
            onClick={() => setEditing((v) => !v)}
            disabled={sorted}
            title={sorted ? "Sort by Saved to edit" : undefined}
            className={`rounded px-1.5 py-0.5 text-[11px] font-semibold transition-colors ${
              editing
                ? "bg-[#00e676]/15 text-[#00e676]"
                : "text-[#787b86] hover:bg-[#1e222d] hover:text-white"
            } disabled:opacity-40`}
          >
            {editing ? "Done" : "Edit"}
          </button>
        </div>
      </div>

      {/* Rows */}
      <div className="max-h-[55vh] overflow-y-auto">
        {previewSymbols.length === 0 && (
          <p className="py-4 text-center text-sm text-[#787b86]">
            Watchlist is empty. Search to add tickers.
          </p>
        )}
        {previewSymbols.map((sym, i) => {
          const isCurrent = sym === currentSymbol;
          const isDragging = dragIdx !== null && i === dragOverIdx && dragIdx !== dragOverIdx;
          return (
            <div
              key={sym}
              ref={(el) => { rowRefs.current[i] = el; }}
              className={`group flex min-h-11 items-center gap-2 rounded-lg px-2 text-sm transition-colors ${
                isDragging
                  ? "bg-[#2962ff]/15"
                  : isCurrent
                    ? "bg-[#00e676]/15 font-bold text-[#00e676]"
                    : "text-[#d1d4dc] hover:bg-[#1e222d]"
              }`}
              onPointerMove={editing ? handleDragMove : undefined}
              onPointerUp={editing ? handleDragEnd : undefined}
              onPointerCancel={editing ? handleDragEnd : undefined}
            >
              {/* Drag handle (W3), only in edit mode + saved sort */}
              {editing && !sorted && (
                <span
                  className="flex shrink-0 cursor-grab items-center text-[#787b86] active:cursor-grabbing"
                  style={{ touchAction: "none" }}
                  onPointerDown={(e) => handleDragStart(e, i)}
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true">
                    <path d="M8 6h2v2H8zm6 0h2v2h-2zM8 11h2v2H8zm6 0h2v2h-2zM8 16h2v2H8zm6 0h2v2h-2z" fill="currentColor" />
                  </svg>
                </span>
              )}

              {/* Symbol label: click loads */}
              <button
                type="button"
                className="min-w-0 flex-1 truncate text-left"
                onClick={() => { if (!editing) onChoose(sym); }}
                disabled={editing}
              >
                {sym}
              </button>

              {/* Price column (W4) */}
              {showPrices && prices && (
                <span className="shrink-0 tabular-nums text-[12px] text-[#787b86]">
                  {formatWatchlistPrice(prices[sym])}
                </span>
              )}

              {/* Star toggle (Tony Dec 25 2026): filled star on
                  every watchlist row; tap removes without
                  loading. Edit mode keeps the X instead. */}
              {!editing && (
                <button
                  type="button"
                  aria-label={`Remove ${sym} from watchlist`}
                  onClick={() => onRemove(sym)}
                  className="flex shrink-0 items-center justify-center rounded-full p-1 text-[#f5c518] transition-colors hover:bg-[#2a2e39]"
                >
                  <StarIcon filled />
                </button>
              )}

              {/* Remove in edit mode (W3) */}
              {editing && (
                <button
                  type="button"
                  aria-label={`Remove ${sym}`}
                  onClick={() => onRemove(sym)}
                  className="flex shrink-0 items-center justify-center rounded-full p-1 text-[#787b86] transition-colors hover:bg-[#2a2e39] hover:text-[#ff8a80]"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true">
                    <path d="M5 5l14 14M19 5L5 19" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
                  </svg>
                </button>
              )}

              {/* Current check */}
              {!editing && isCurrent && (
                <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0">
                  <path d="M4 12.5l5 5L20 6.5" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

// Dedicated watchlist pane (Tony Dec 25 2026: "Watchlist gets
// its own pane", quick-select the existing watchlist). Overlay
// like the ticker search pane; search stays its own pane with
// star-to-add. Rows: price, filled star removes, Edit reorder,
// sort, tap loads and closes.
export function WatchlistPane({
  onClose,
  ...props
}: WatchlistProps & { onClose: () => void }) {
  return (
    <div className="fixed inset-0 z-[100] bg-black/70" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Watchlist"
        className="mx-auto mt-[12vh] w-[min(520px,90vw)] rounded-2xl border border-[#2a2e39] bg-[#131722] p-3 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <Watchlist {...props} showPrices />
        <p className="mt-2 px-1 text-xs opacity-60">
          Tap a row to load it. Star removes. Search adds.
        </p>
      </div>
    </div>
  );
}
