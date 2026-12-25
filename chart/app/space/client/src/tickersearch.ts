// Typing search (Tony Dec 24 2026, backlog T1-T3): on desktop,
// typing a letter/number anywhere on the chart opens the ticker
// pane with that character in the box; Enter always loads what
// was typed (never the stale first row still on screen while
// results for the typed text are in flight); Up/Down move a
// visible highlight that Enter loads. Pure decisions live here
// so the guards and the Enter resolution are unit-testable;
// tickerpane.tsx owns the state, focus, and rendering. Space wrapper
// concern; core static HTML keeps click-to-open, core parity
// pending packaging.

export interface TickerSearchKey {
  key: string;
  ctrlKey: boolean;
  metaKey: boolean;
  altKey: boolean;
  isComposing?: boolean;
}

export interface TickerSearchContext {
  // Phone layout never opens search by typing (no hardware
  // keyboard; the pane stays tap-to-open there).
  isMobile: boolean;
  // A dialog/sheet/menu other than the ticker pane itself is
  // open (Make setup, Manage, Indicators, timeframe, drawing
  // menu): typing belongs to it, not to search.
  dialogOpen: boolean;
  // A ray is armed/being placed or TP/SL/exit picking is live:
  // typing must not steal the gesture.
  drawing: boolean;
  // Focus is in a real text-entry field (see isTextEntryTarget).
  targetIsTextEntry: boolean;
}

// Stricter than the drawing keys' "is this a field" check:
// clicking an indicator checkbox or a timeframe button leaves
// focus on that control, and typing must still open search
// (backlog T2). Only fields that consume typed characters
// count: text-like inputs, textarea, select, contentEditable.
const TEXT_INPUT_TYPES = new Set([
  "",
  "text",
  "search",
  "number",
  "email",
  "password",
  "tel",
  "url",
  "date",
  "datetime-local",
  "month",
  "week",
  "time",
]);

export function isTextEntryTarget(target: unknown): boolean {
  if (!target || typeof target !== "object") return false;
  const el = target as {
    tagName?: unknown;
    type?: unknown;
    isContentEditable?: unknown;
  };
  if (el.isContentEditable === true) return true;
  const tag = typeof el.tagName === "string" ? el.tagName : "";
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag === "INPUT") {
    const type = typeof el.type === "string" ? el.type.toLowerCase() : "";
    return TEXT_INPUT_TYPES.has(type);
  }
  return false;
}

// One plain letter/number keypress starts (or, with the pane
// already open but focus elsewhere, continues) ticker search.
// Modified keys keep their existing jobs: Ctrl/Cmd+Z undo,
// Ctrl/Cmd+Up/Down zoom, Shift frees the snap (Shift+letter is
// just an uppercase letter, allowed).
export function shouldStartTickerSearch(
  key: TickerSearchKey,
  ctx: TickerSearchContext,
): boolean {
  if (key.ctrlKey || key.metaKey || key.altKey || key.isComposing) {
    return false;
  }
  if (!/^[a-zA-Z0-9]$/.test(key.key)) return false;
  if (ctx.isMobile || ctx.dialogOpen || ctx.drawing) return false;
  if (ctx.targetIsTextEntry) return false;
  return true;
}

export function clampHighlight(highlight: number, count: number): number {
  if (count <= 0) return 0;
  return Math.max(0, Math.min(highlight, count - 1));
}

// Up/Down move the highlight one row, stopping at the ends
// (no wrap: holding Down lands on the last row and stays).
export function moveHighlight(
  highlight: number,
  delta: number,
  count: number,
): number {
  return clampHighlight(highlight + delta, count);
}

export type TickerEnterResolution =
  | { action: "choose"; symbol: string }
  | { action: "wait" }
  | { action: "none" };

// Enter resolution (T1): the rows on screen may still be the
// previous query's (placeholder data) or the debounce may not
// have fired yet, so Enter only picks a row when the results
// provably belong to the typed text; otherwise it waits for
// those results and picks then. Nonsense (results arrived,
// nothing matches) chooses nothing and the chart stays put.
// Catalog-unavailable fallback rows are the unfiltered
// Favorites list, so a typed query there only picks a Favorite
// the typed text actually names (exact symbol, bare base, or
// prefix), never the first Favorite by default.
export function resolveTickerEnter(args: {
  typed: string;
  // The query the current search data was fetched for.
  resultsFor: string;
  // True while the shown data is the previous query's.
  placeholder: boolean;
  catalogFallback: boolean;
  results: readonly { symbol: string }[];
  highlight: number;
}): TickerEnterResolution {
  const typed = args.typed.trim();
  if (args.placeholder || args.resultsFor !== typed) {
    return { action: "wait" };
  }
  if (args.catalogFallback && typed) {
    const q = typed.toUpperCase().replace(/[\s/_-]/g, "");
    const exact = args.results.find(
      (r) => r.symbol === q || r.symbol === `${q}USDT`,
    );
    const prefixed = args.results.find((r) => r.symbol.startsWith(q));
    const hit = exact ?? prefixed;
    return hit ? { action: "choose", symbol: hit.symbol } : { action: "none" };
  }
  const row = args.results[clampHighlight(args.highlight, args.results.length)];
  return row ? { action: "choose", symbol: row.symbol } : { action: "none" };
}
