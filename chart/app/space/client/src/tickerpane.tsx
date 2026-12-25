// The centered ticker pane (Epic 3.2, moved out of App.tsx
// unchanged): search state, the catalog query and its results,
// the pane's effects, and its JSX. App.tsx keeps paneOpen (the
// quick-switch hint, global Escape, and slide column use it) and
// chooseSymbol. The watchlist UI builds here next (W2). Pure
// decisions stay in tickersearch.ts.
//
// Three hooks instead of one, because effects register in call
// order and App calls each where its code used to sit:
//   useTickerPane            state, debounce, query, results
//   useTickerPaneKeys        focus + type-anywhere search; must
//                            register before App's global keydown
//   useTickerPaneResolution  pending Enter + highlight scroll
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { actionFields } from "@hatch/space-sdk/fields" with { type: "macro" };
import type { Actions } from "../../server/src/actions";
import { api } from "./api";
import {
  clampHighlight,
  isTextEntryTarget,
  moveHighlight,
  resolveTickerEnter,
  shouldStartTickerSearch,
} from "./tickersearch";
import { StarIcon } from "./watchlistview";

const FIELDS = actionFields<typeof Actions>();

export function useTickerPane({
  paneOpen,
  favorites,
}: {
  paneOpen: boolean;
  favorites: string[];
}) {
  const [favFilter, setFavFilter] = useState("");
  // All Bitunix tickers (Dec 20 2026): the pane searches the
  // core catalog (searchSymbols -> core search_catalog, ranking
  // and precision core-owned); typing debounces 150ms so a
  // keystroke burst is one core call, Favorites pinned on empty.
  const [tickerQuery, setTickerQuery] = useState("");
  useEffect(() => {
    const id = window.setTimeout(() => setTickerQuery(favFilter.trim()), 150);
    return () => window.clearTimeout(id);
  }, [favFilter]);
  const tickerInputRef = useRef<HTMLInputElement | null>(null);
  // Typing search (Tony Dec 24 2026, backlog T1-T3): the
  // highlighted result row (Up/Down move it, Enter loads it,
  // typing resets it to the first row) and a pending Enter:
  // Enter pressed before results for the typed text arrived
  // waits for exactly those results instead of loading the
  // stale first row on screen. Editing the text, Escape, or
  // closing the pane cancels the wait; the chart never
  // switches on a cancelled or unmatched Enter.
  const [tickerHighlight, setTickerHighlight] = useState(0);
  const pendingTickerEnterRef = useRef<string | null>(null);
  const tickerRowRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const tickerSearchQuery = useQuery({
    queryKey: ["tickerSearch", tickerQuery],
    queryFn: () => api.searchSymbols({ query: tickerQuery }),
    enabled: paneOpen,
    staleTime: 60_000,
    placeholderData: (prev) => prev,
  });
  // Catalog search results (core-ranked). Before the first
  // answer, or when the catalog is unreachable, the pane keeps
  // Favorites and says so; a typed query with no matches is an
  // honest empty, never favorites dressed as results.
  const searchData = tickerSearchQuery.data;
  const catalogError = searchData?.error ?? null;
  // Stale/partial catalog results stay selectable (labeled
  // stale below); Favorites fallback only before the first
  // answer or when the catalog returned nothing at all.
  const catalogFallback =
    !searchData || (catalogError !== null && searchData.results.length === 0);
  // W2: star state from the watchlist, not core's catalog flag.
  const favSet = new Set(favorites);
  const tickerResults =
    catalogFallback
      ? favorites.map((f) => ({
          symbol: f,
          base: f,
          quote: "",
          name: null as string | null,
          precision: 2,
          spot: false,
          futures: false,
          favorite: true,
        }))
      : searchData.results.map((r) => ({
          ...r,
          favorite: favSet.has(r.symbol),
        }));
  function cancelPending() {
    pendingTickerEnterRef.current = null;
  }
  // A symbol was chosen: next open starts empty on the first row.
  function reset() {
    pendingTickerEnterRef.current = null;
    setFavFilter("");
    setTickerHighlight(0);
  }
  return {
    cancelPending,
    reset,
    setTickerHighlight,
    // Everything <TickerPane> and the effect hooks below read.
    view: {
      tickerInputRef,
      pendingTickerEnterRef,
      tickerRowRefs,
      favFilter,
      setFavFilter,
      tickerQuery,
      setTickerQuery,
      tickerHighlight,
      setTickerHighlight,
      tickerSearchQuery,
      searchData,
      catalogError,
      catalogFallback,
      tickerResults,
    },
  };
}

type TickerPaneState = ReturnType<typeof useTickerPane>;

export function useTickerPaneKeys(
  pane: TickerPaneState,
  {
    paneOpen,
    setPaneOpen,
    isMobile,
    dialogOpen,
    drawing,
    debugLog,
  }: {
    paneOpen: boolean;
    setPaneOpen: (open: boolean) => void;
    isMobile: boolean;
    dialogOpen: boolean;
    // Called per keypress: reads gesture state that changes
    // without a render. Memoize it; its identity is a dep.
    drawing: () => boolean;
    debugLog: (event: string, detail?: string) => void;
  },
) {
  const {
    tickerInputRef,
    pendingTickerEnterRef,
    setFavFilter,
    setTickerHighlight,
  } = pane.view;
  // Core focuses the pane search box when the ticker pane opens.
  // Caret to the end so a pane opened by typing keeps appending
  // ("b" then "tc" is "btc", never "tcb").
  useEffect(() => {
    if (!paneOpen) return;
    const el = tickerInputRef.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paneOpen]);

  // Type-anywhere search (T2): on desktop a plain letter/number
  // opens the ticker pane with that character in the box, so
  // typing "b" starts suggesting BTC and the other B tickers.
  // Guarded against phone layout, text fields (a checkbox or
  // timeframe button holding focus does not block it), open
  // dialogs/sheets/menus, and drawing/picking. With the pane
  // already open but focus elsewhere (a result row clicked),
  // typing appends and refocuses instead of dropping letters.
  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if (
        !shouldStartTickerSearch(e, {
          isMobile,
          dialogOpen,
          drawing: drawing(),
          targetIsTextEntry: isTextEntryTarget(e.target),
        })
      ) {
        return;
      }
      e.preventDefault();
      debugLog("type-search", `key=${e.key} pane=${paneOpen ? "open" : "closed"}`);
      pendingTickerEnterRef.current = null;
      setTickerHighlight(0);
      if (paneOpen) {
        setFavFilter((prev) => (prev + e.key).slice(0, 30));
      } else {
        setFavFilter(e.key);
        setPaneOpen(true);
      }
      requestAnimationFrame(() => {
        const el = tickerInputRef.current;
        if (!el) return;
        el.focus();
        el.setSelectionRange(el.value.length, el.value.length);
      });
    };
    window.addEventListener("keydown", down);
    return () => window.removeEventListener("keydown", down);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    isMobile,
    paneOpen,
    dialogOpen,
    drawing,
  ]);
}

export function useTickerPaneResolution(
  pane: TickerPaneState,
  {
    paneOpen,
    onChoose,
  }: {
    paneOpen: boolean;
    onChoose: (symbol: string) => void;
  },
) {
  const {
    pendingTickerEnterRef,
    tickerRowRefs,
    tickerQuery,
    tickerHighlight,
    tickerSearchQuery,
    catalogFallback,
    tickerResults,
  } = pane.view;
  // Pending Enter (T1): resolve only against results fetched
  // for the exact typed text. A failed search request clears
  // the wait and leaves the chart where it is, like a
  // no-match result.
  useEffect(() => {
    const typed = pendingTickerEnterRef.current;
    if (typed === null || !paneOpen) return;
    if (tickerSearchQuery.isError && tickerQuery === typed) {
      pendingTickerEnterRef.current = null;
      return;
    }
    const resolution = resolveTickerEnter({
      typed,
      resultsFor: tickerQuery,
      placeholder: tickerSearchQuery.isPlaceholderData,
      catalogFallback,
      results: tickerResults,
      highlight: tickerHighlight,
    });
    if (resolution.action === "wait") return;
    pendingTickerEnterRef.current = null;
    if (resolution.action === "choose") onChoose(resolution.symbol);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    paneOpen,
    tickerQuery,
    tickerSearchQuery.data,
    tickerSearchQuery.isPlaceholderData,
    tickerSearchQuery.isError,
    catalogFallback,
    tickerHighlight,
  ]);
  // Highlight follows into view (T3): arrowing past the visible
  // rows scrolls the list, never the page (locked shell).
  useEffect(() => {
    if (!paneOpen) return;
    tickerRowRefs.current[
      clampHighlight(tickerHighlight, tickerResults.length)
    ]?.scrollIntoView({ block: "nearest" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paneOpen, tickerHighlight, tickerResults.length]);
}

// Centered ticker pane (core render()): search box on top,
// Favorites pinned on empty query, core catalog results
// while typing (all Bitunix tickers, futures-only badged).
// Typing anywhere on desktop opens it (T2); Up/Down move
// the highlight (T3); Enter loads the highlighted row of
// the results for the typed text, waiting for them if
// they are still in flight (T1); Escape closes and
// cancels a waiting Enter.
export function TickerPane({
  tickerInputRef,
  pendingTickerEnterRef,
  tickerRowRefs,
  favFilter,
  setFavFilter,
  tickerQuery,
  setTickerQuery,
  tickerHighlight,
  setTickerHighlight,
  tickerSearchQuery,
  searchData,
  catalogError,
  catalogFallback,
  tickerResults,
  isMobile,
  symbol,
  onChoose,
  onPrefetch,
  onClose,
  onToggleStar,
}: TickerPaneState["view"] & {
  isMobile: boolean;
  // The symbol on the chart now.
  symbol: string;
  onChoose: (symbol: string) => void;
  onPrefetch: (symbol: string) => void;
  // Cancels a waiting Enter and closes the pane.
  onClose: () => void;
  // W2 star toggle: add/remove from watchlist.
  onToggleStar?: (symbol: string, inList: boolean) => void;
}) {
  return (
    <div
      className="fixed inset-0 z-[100] bg-black/70"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Search ticker"
        className="mx-auto mt-[12vh] w-[min(520px,90vw)] rounded-2xl border border-[#2a2e39] bg-[#131722] p-3 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <input
          {...FIELDS.searchSymbols.query}
          ref={tickerInputRef}
          aria-label="Search tickers"
          placeholder="Search all Bitunix tickers"
          value={favFilter}
          onChange={(e) => {
            // Editing supersedes a waiting Enter and puts
            // the highlight back on the first result.
            pendingTickerEnterRef.current = null;
            setTickerHighlight(0);
            setFavFilter(e.target.value);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              const typed = favFilter.trim();
              const resolution = resolveTickerEnter({
                typed,
                resultsFor: tickerQuery,
                placeholder: tickerSearchQuery.isPlaceholderData,
                catalogFallback,
                results: tickerResults,
                highlight: tickerHighlight,
              });
              if (resolution.action === "choose") {
                pendingTickerEnterRef.current = null;
                onChoose(resolution.symbol);
              } else if (resolution.action === "wait") {
                // Flush the debounce: fetch the typed text
                // now, pick from its results when they land.
                pendingTickerEnterRef.current = typed;
                setTickerQuery(typed);
              } else {
                pendingTickerEnterRef.current = null;
              }
            } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              setTickerHighlight((h) =>
                moveHighlight(
                  h,
                  e.key === "ArrowDown" ? 1 : -1,
                  tickerResults.length,
                ),
              );
            } else if (e.key === "Escape") {
              onClose();
            }
          }}
          autoCapitalize="characters"
          autoCorrect="off"
          className={`w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-3 py-2.5 text-white outline-none placeholder:text-[#787b86] focus:border-[#2962ff] ${isMobile ? "text-base" : "text-sm"}`}
        />
        <div className="mb-1 mt-3 px-1 text-[13px] font-semibold text-[#787b86]">
          {favFilter.trim() ? "Results" : "Watchlist"}
        </div>
        <div className="max-h-[55vh] overflow-y-auto">
          {tickerResults.map((r, i) => (
            <button
              key={r.symbol}
              ref={(el) => {
                tickerRowRefs.current[i] = el;
              }}
              type="button"
              aria-label={`Show ${r.symbol}`}
              aria-pressed={symbol === r.symbol}
              data-highlighted={
                i ===
                clampHighlight(tickerHighlight, tickerResults.length)
                  ? "true"
                  : undefined
              }
              // Pointerdown is click intent; hover/focus no
              // longer preload, so sweeping the mouse or
              // arrowing the highlight (T3) never bursts
              // chart fetches down the list.
              onPointerDown={() => onPrefetch(r.symbol)}
              onClick={() => onChoose(r.symbol)}
              className={`flex min-h-11 w-full items-center gap-2 rounded-lg px-3 text-left text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff] ${
                i ===
                clampHighlight(tickerHighlight, tickerResults.length)
                  ? symbol === r.symbol
                    ? "bg-[#00e676]/25 font-bold text-[#00e676] ring-1 ring-inset ring-[#00e676]/60"
                    : "bg-[#2a2e39] text-white ring-1 ring-inset ring-[#434651]"
                  : symbol === r.symbol
                    ? "bg-[#00e676]/15 font-bold text-[#00e676]"
                    : "text-[#d1d4dc] hover:bg-[#1e222d] active:bg-[#2a2e39]"
              }`}
            >
              <span className="shrink-0">{r.symbol}</span>
              {r.name && (
                <span className="min-w-0 truncate text-xs opacity-60">
                  {r.name}
                </span>
              )}
              <span className="ml-auto flex shrink-0 items-center gap-2">
                {/* W2 star toggle: filled = in watchlist. Click
                    adds/removes without loading the symbol or
                    closing the pane. Shows on watchlist rows and
                    search results (Tony Dec 25 2026: stars were
                    missing on the watchlist rows themselves). */}
                {onToggleStar && (
                  <button
                    type="button"
                    aria-label={
                      r.favorite
                        ? `Remove ${r.symbol} from watchlist`
                        : `Add ${r.symbol} to watchlist`
                    }
                    onClick={(e) => {
                      e.stopPropagation();
                      onToggleStar(r.symbol, r.favorite);
                    }}
                    className={`flex items-center justify-center rounded-full p-1 transition-colors hover:bg-[#2a2e39] ${
                      r.favorite ? "text-[#f5c518]" : "text-[#787b86]"
                    }`}
                  >
                    <StarIcon filled={r.favorite} />
                  </button>
                )}
                {r.futures && !r.spot && (
                  <span className="rounded-full border border-[#2a2e39] px-2 py-0.5 text-[11px] opacity-70">
                    futures only
                  </span>
                )}
                {symbol === r.symbol && (
                  <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
                    <path d="M4 12.5l5 5L20 6.5" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                )}
              </span>
            </button>
          ))}
          {tickerResults.length === 0 && (
            <p className="py-2 text-sm opacity-70">
              {tickerSearchQuery.isFetching
                ? "Searching Bitunix tickers…"
                : "No Bitunix ticker matches."}
            </p>
          )}
        </div>
        <div className="mt-2 px-1 text-xs opacity-60">
          {catalogFallback && catalogError
            ? "Catalog unavailable, Watchlist only."
            : searchData
              ? `${searchData.count} Bitunix tickers${
                  favFilter.trim() && searchData.total > tickerResults.length
                    ? ` · first ${tickerResults.length} of ${searchData.total}`
                    : ""
                }${searchData.stale ? " · catalog may be stale" : ""}`
              : ""}
        </div>
      </div>
    </div>
  );
}
