// Watchlist UI component (Epic 4 W2, Dec 25 2026): reused
// by the ticker pane (empty-query section) and the desktop
// panel. Rows: symbol, tap loads, current check.

export interface WatchlistProps {
  symbols: string[];
  prices?: Record<string, number | null>;
  currentSymbol: string;
  onChoose: (symbol: string) => void;
  onRemove: (symbol: string) => void;
  onMove: (symbol: string, toIndex: number) => void;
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
  currentSymbol,
  onChoose,
}: WatchlistProps) {
  return (
    <div>
      <div className="mb-1 flex items-center justify-between px-1">
        <span className="text-[13px] font-semibold text-[#787b86]">
          Watchlist
        </span>
      </div>

      <div className="max-h-[55vh] overflow-y-auto">
        {symbols.length === 0 && (
          <p className="py-4 text-center text-sm text-[#787b86]">
            Watchlist is empty. Search to add tickers.
          </p>
        )}
        {symbols.map((sym) => {
          const isCurrent = sym === currentSymbol;
          return (
            <div
              key={sym}
              className={`group flex min-h-11 items-center gap-2 rounded-lg px-2 text-sm transition-colors ${
                isCurrent
                  ? "bg-[#00e676]/15 font-bold text-[#00e676]"
                  : "text-[#d1d4dc] hover:bg-[#1e222d]"
              }`}
            >
              <button
                type="button"
                className="min-w-0 flex-1 truncate text-left"
                onClick={() => onChoose(sym)}
              >
                {sym}
              </button>

              {!isCurrent ? null : (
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
