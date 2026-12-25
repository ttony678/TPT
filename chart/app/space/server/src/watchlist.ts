// Pure watchlist op logic (Epic 4 W1, Dec 25 2026): apply
// add/remove/move ops to a symbol list without touching the
// DB. Used by Space actions.ts. Intentional duplicate of
// client/src/watchlist.ts — client bundle must not import
// server code (hosted build has a different server tree).
// Keep both files in sync when changing the logic.
// Cap 50 symbols; add past cap is a no-op.

export const WATCHLIST_CAP = 50;

export type WatchlistOp =
  | { op: "add"; symbol: string }
  | { op: "remove"; symbol: string }
  | { op: "move"; symbol: string; toIndex: number };

export function applyWatchlistOp(
  list: string[],
  op: WatchlistOp,
): string[] {
  switch (op.op) {
    case "add": {
      if (list.includes(op.symbol)) return list;
      if (list.length >= WATCHLIST_CAP) return list;
      return [...list, op.symbol];
    }
    case "remove": {
      const idx = list.indexOf(op.symbol);
      if (idx === -1) return list;
      const next = [...list];
      next.splice(idx, 1);
      return next;
    }
    case "move": {
      const from = list.indexOf(op.symbol);
      if (from === -1) return list;
      const to = Math.max(0, Math.min(op.toIndex, list.length - 1));
      if (from === to) return list;
      const next = [...list];
      next.splice(from, 1);
      next.splice(to, 0, op.symbol);
      return next;
    }
  }
}

// Pure helpers for client sort (W5).
export type SortMode = "saved" | "az" | "za";

export function sortSymbols(
  list: string[],
  mode: SortMode,
): string[] {
  if (mode === "saved") return list;
  const sorted = [...list].sort((a, b) => a.localeCompare(b));
  return mode === "za" ? sorted.reverse() : sorted;
}

export function nextSortMode(mode: SortMode): SortMode {
  if (mode === "saved") return "az";
  if (mode === "az") return "za";
  return "saved";
}

// Pure helper for client move preview (W3 drag).
export function moveItem(
  list: string[],
  fromIndex: number,
  toIndex: number,
): string[] {
  if (fromIndex < 0 || fromIndex >= list.length) return list;
  const to = Math.max(0, Math.min(toIndex, list.length - 1));
  if (fromIndex === to) return list;
  const next = [...list];
  const [item] = next.splice(fromIndex, 1);
  next.splice(to, 0, item!);
  return next;
}

// Price format for watchlist (W4): enough significant digits
// that tiny prices (PEPE-like) never show 0.00, large prices
// stay concise. null/undefined/NaN shows dash.
export function formatWatchlistPrice(
  price: number | null | undefined,
): string {
  if (price == null || !Number.isFinite(price)) return "\u2014";
  if (price >= 1) {
    return price >= 10000
      ? price.toLocaleString("en-US", { maximumFractionDigits: 0 })
      : price.toLocaleString("en-US", {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        });
  }
  // Tiny price: show 4 significant digits minimum so e.g.
  // 0.00001234 never collapses to 0.00.
  const sig = Math.max(4, -Math.floor(Math.log10(price)) + 2);
  return price.toFixed(Math.min(sig, 12));
}
