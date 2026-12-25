// Pure watchlist helpers (Epic 4, Dec 25 2026). Client-side copy
// of the logic in server/src/watchlist.ts — duplication is
// intentional: client bundle must not import server code (the
// hosted build has a different server tree), and these functions
// are small enough that a shared package is not worth it. Keep
// the two files in sync when changing the logic.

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
