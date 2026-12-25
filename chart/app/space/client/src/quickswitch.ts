// Slide-to-pick quick switch (Tony Dec 24 2026, proposal
// briefs/mobile-quick-switch-proposal-20261224.md, Q1+Q2
// timeframe slide, Q3 ticker slide after Tony's iPhone
// approval of the gesture, Q4 hint in App.tsx).
// Press the button, a column rises above the thumb, slide to
// a row, release to switch. Normal tap unchanged. Nothing
// loads until release; sliding away cancels; releasing on
// the current choice changes nothing (cursor, selection,
// zoom, undo all survive because chooseTf/chooseSymbol are
// never called).
//
// Row order is bottom-to-top, index 0 nearest the thumb.
// Tony's ordering (Dec 24 2026, inverse of the proposal):
// higher timeframes away from the thumb, so timeframe rows
// are [1w, 1d, 4h, 1h, 30m] bottom-to-top. The ticker slide
// (Q3) inverts the same way: favorites/watchlist item #1
// sits nearest the thumb at the bottom and the list reads
// upward, so the top of his list is the first he reaches.
//
// Pure transitions only, same shape as pick.ts: App.tsx owns
// geometry measurement, rendering, timers, and applies the
// effects these return. The machine tracks its own pointer
// id and never trusts the chart's finger list (phantom
// finger note in the proposal).

export const QS_SLIDE_PX = 10; // slide up this far to open
export const QS_HOLD_MS = 250; // or hold this long to open
export const QS_REST_MS = 150; // rest on a row -> preload (Q3)
export const QS_ROW_H = 48; // column row height, px
// Sideways slack around the column before the highlight
// drops (slide-away cancel zone), and overshoot past the
// top row that still counts as the top row (30m is the
// longest slide; a natural overshoot must not cancel it).
export const QS_X_SLACK_PX = 28;
export const QS_TOP_OVERSHOOT_PX = 28;

// Why a slide may not start. "drawing" is the only guard
// with feedback (notice, ray stays put); the rest are
// silent: picking hides the bar anyway, and a finger on
// the chart means this press is not a lone thumb.
export type QsGuard = "none" | "drawing" | "picking" | "chart-busy";

// Column geometry in client coords, measured by App.tsx at
// pointerdown: rows stack upward from `bottom` (just above
// the button), index 0 at the bottom.
export interface QsGeom {
  left: number;
  right: number;
  bottom: number;
  rowH: number;
  count: number;
}

export type QsG =
  | { k: "idle" }
  // Finger down, not yet opened: release is a normal tap
  // (including a slow tap under the hold threshold).
  | { k: "pressed"; id: number; x0: number; y0: number; t0: number }
  // Column open. `slid` latches once the finger has moved
  // up past the threshold or highlighted a row: a hold-open
  // released on the button without ever sliding is still a
  // normal tap, but once slid, releasing off-row cancels.
  | {
      k: "open";
      id: number;
      x0: number;
      y0: number;
      highlight: number | null;
      slid: boolean;
      highlightSince: number | null;
      rested: boolean;
    }
  // Guarded press (drawing / picking / chart busy): the
  // slide never opens. A slide attempt while drawing asks
  // for the notice once and suppresses the tap; a plain
  // tap still falls through to the button's onClick.
  // `t0` gates the hold notice at QS_HOLD_MS like the
  // open path, so a tap held past one App tick (40ms)
  // but under the hold threshold stays a normal tap.
  | {
      k: "blocked";
      id: number;
      x0: number;
      y0: number;
      t0: number;
      guard: Exclude<QsGuard, "none">;
      noticed: boolean;
      attempted: boolean;
    };

// Row index under a point, or null in the cancel zone
// (sideways away, back down on/below the button, or past
// the top overshoot). Pure geometry so tests pin it.
export function qsRowAt(geom: QsGeom, x: number, y: number): number | null {
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  if (x < geom.left - QS_X_SLACK_PX || x > geom.right + QS_X_SLACK_PX)
    return null;
  const up = geom.bottom - y;
  if (up < 0) return null;
  const idx = Math.floor(up / geom.rowH);
  if (idx < geom.count) return idx;
  // Past the top row: within overshoot still the top row.
  if (up <= geom.count * geom.rowH + QS_TOP_OVERSHOOT_PX)
    return geom.count - 1;
  return null;
}

// Ticker slide rows (Q3), bottom-to-top: favorites in
// Tony's inverted order, list item #1 nearest the thumb
// and the list reading upward, then "All tickers" on top
// (symbol null) opening the existing search. The current
// ticker's row index is favorites.indexOf(symbol); -1 when
// it is not a favorite, so no release reads as "keep" and
// every favorite release switches. Resting 150ms on a
// favorite row preloads it (qsTick "rest"); the All
// tickers row preloads nothing.
export interface QsTickerRow {
  symbol: string | null; // null = All tickers (search)
  label: string;
}

export function qsShortSymbol(symbol: string): string {
  return symbol.endsWith("USDT") ? symbol.slice(0, -4) : symbol;
}

// W2: cap at 7 symbols + "All tickers" so the column fits
// landscape without scrolling. The first 7 of the user's
// watchlist are the slide rows; "All tickers" opens search.
export const QS_TICKER_CAP = 7;

export function qsTickerRows(favorites: string[]): QsTickerRow[] {
  return [
    ...favorites.slice(0, QS_TICKER_CAP).map((symbol) => ({ symbol, label: qsShortSymbol(symbol) })),
    { symbol: null, label: "All tickers" },
  ];
}

export type QsDownEffect = "pressed" | "blocked" | "ignore";

export function qsDown(
  g: QsG,
  ev: { id: number; touch: boolean; x: number; y: number; now: number; guard: QsGuard },
): { g: QsG; effect: QsDownEffect } {
  // Touch only, one slide at a time. A second finger while
  // a slide is live is an interrupt (qsInterrupt), handled
  // by App.tsx, not a new press.
  if (!ev.touch || g.k !== "idle") return { g, effect: "ignore" };
  if (ev.guard !== "none")
    return {
      g: {
        k: "blocked",
        id: ev.id,
        x0: ev.x,
        y0: ev.y,
        t0: ev.now,
        guard: ev.guard,
        noticed: false,
        attempted: false,
      },
      effect: "blocked",
    };
  return {
    g: { k: "pressed", id: ev.id, x0: ev.x, y0: ev.y, t0: ev.now },
    effect: "pressed",
  };
}

export type QsMoveEffect =
  | "open" // threshold crossed: show the column
  | "highlight" // highlight changed (read g.highlight)
  | "notice-drawing" // slide attempted while drawing
  | "ignore";

export function qsMove(
  g: QsG,
  ev: { id: number; x: number; y: number; now: number; geom: QsGeom },
): { g: QsG; effect: QsMoveEffect } {
  switch (g.k) {
    case "idle":
      return { g, effect: "ignore" };
    case "pressed": {
      if (ev.id !== g.id) return { g, effect: "ignore" };
      if (g.y0 - ev.y < QS_SLIDE_PX) return { g, effect: "ignore" };
      const highlight = qsRowAt(ev.geom, ev.x, ev.y);
      return {
        g: {
          k: "open",
          id: g.id,
          x0: g.x0,
          y0: g.y0,
          highlight,
          slid: true,
          highlightSince: highlight === null ? null : ev.now,
          rested: false,
        },
        effect: "open",
      };
    }
    case "open": {
      if (ev.id !== g.id) return { g, effect: "ignore" };
      const highlight = qsRowAt(ev.geom, ev.x, ev.y);
      const slid = g.slid || g.y0 - ev.y >= QS_SLIDE_PX || highlight !== null;
      if (highlight === g.highlight && slid === g.slid)
        return { g, effect: "ignore" };
      return {
        g: {
          ...g,
          highlight,
          slid,
          highlightSince:
            highlight === g.highlight ? g.highlightSince : highlight === null ? null : ev.now,
          rested: highlight === g.highlight ? g.rested : false,
        },
        effect: "highlight",
      };
    }
    case "blocked": {
      if (ev.id !== g.id) return { g, effect: "ignore" };
      if (g.y0 - ev.y < QS_SLIDE_PX) return { g, effect: "ignore" };
      if (g.guard === "drawing" && !g.noticed)
        return { g: { ...g, noticed: true, attempted: true }, effect: "notice-drawing" };
      if (!g.attempted) return { g: { ...g, attempted: true }, effect: "ignore" };
      return { g, effect: "ignore" };
    }
  }
}

// Hold-to-open and rest-to-preload, driven by an App.tsx
// timer while a press/slide is live. `geom`/`x`/`y` are the
// finger's last known position so a hold-open highlights
// the row already under the thumb (usually none: the thumb
// is still on the button).
export type QsTickEffect = "open" | "rest" | "notice-drawing" | "ignore";

export function qsTick(
  g: QsG,
  ev: { now: number; x: number; y: number; geom: QsGeom },
): { g: QsG; effect: QsTickEffect } {
  switch (g.k) {
    case "pressed": {
      if (ev.now - g.t0 < QS_HOLD_MS) return { g, effect: "ignore" };
      const highlight = qsRowAt(ev.geom, ev.x, ev.y);
      return {
        g: {
          k: "open",
          id: g.id,
          x0: g.x0,
          y0: g.y0,
          highlight,
          slid: highlight !== null,
          highlightSince: highlight === null ? null : ev.now,
          rested: false,
        },
        effect: "open",
      };
    }
    case "open": {
      if (
        g.highlight !== null &&
        !g.rested &&
        g.highlightSince !== null &&
        ev.now - g.highlightSince >= QS_REST_MS
      )
        return { g: { ...g, rested: true }, effect: "rest" };
      return { g, effect: "ignore" };
    }
    case "blocked": {
      // Holding while drawing is also a slide attempt, but
      // only once the full hold threshold passes, same as
      // hold-to-open: App ticks every 40ms, and a plain tap
      // held past one tick must not notice or be swallowed.
      if (ev.now - g.t0 < QS_HOLD_MS) return { g, effect: "ignore" };
      if (g.guard === "drawing" && !g.noticed)
        return { g: { ...g, noticed: true, attempted: true }, effect: "notice-drawing" };
      return { g, effect: "ignore" };
    }
    case "idle":
      return { g, effect: "ignore" };
  }
}

export type QsUpEffect =
  | "tap" // normal tap: let the button's onClick run
  | "choose" // release on a new row: switch once (read index)
  | "keep" // release on the current row: change nothing
  | "cancel" // release in the cancel zone: change nothing
  | "ignore";

export function qsUp(
  g: QsG,
  ev: {
    id: number;
    x: number;
    y: number;
    geom: QsGeom;
    current: number; // row index of the current choice
    lost?: boolean; // pointercancel: touch lost, never choose
  },
): { g: QsG; effect: QsUpEffect; index: number | null; suppressClick: boolean } {
  const done = (
    effect: QsUpEffect,
    index: number | null,
    suppressClick: boolean,
  ) => ({ g: { k: "idle" } as QsG, effect, index, suppressClick });
  switch (g.k) {
    case "idle":
      return { g, effect: "ignore", index: null, suppressClick: false };
    case "pressed":
      if (ev.id !== g.id)
        return { g, effect: "ignore", index: null, suppressClick: false };
      // Never opened: normal tap, slow tap included. A lost
      // touch is not a tap.
      return ev.lost ? done("cancel", null, true) : done("tap", null, false);
    case "blocked":
      if (ev.id !== g.id)
        return { g, effect: "ignore", index: null, suppressClick: false };
      // Slide attempted under a guard: swallow the release
      // so the menu does not open under the notice. Plain
      // tap falls through as today.
      if (g.attempted || ev.lost) return done("cancel", null, true);
      return done("tap", null, false);
    case "open": {
      if (ev.id !== g.id)
        return { g, effect: "ignore", index: null, suppressClick: false };
      if (ev.lost) return done("cancel", null, true);
      // The highlighted row is the one that loads: decide
      // from the release point itself, not the last move.
      const index = qsRowAt(ev.geom, ev.x, ev.y);
      if (index !== null)
        return index === ev.current
          ? done("keep", index, true)
          : done("choose", index, true);
      // Off-row: held open without ever sliding is a tap;
      // slid and released away cancels.
      return g.slid ? done("cancel", null, true) : done("tap", null, false);
    }
  }
}

// Second finger, app hidden, rotation: cancel whatever is
// live. The next touch starts from idle and works normally.
// suppressClick: the interrupted finger may still deliver a
// click when it lifts; App.tsx swallows exactly one.
export function qsInterrupt(g: QsG): {
  g: QsG;
  effect: "cancel" | "ignore";
  suppressClick: boolean;
} {
  if (g.k === "idle") return { g, effect: "ignore", suppressClick: false };
  return { g: { k: "idle" }, effect: "cancel", suppressClick: true };
}
