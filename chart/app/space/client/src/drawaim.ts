// Ray drawing gesture state machine. Mobile (Tony Dec 20
// 2026, second attempt): arm Horizontal/Trend Ray and the aim
// cursor seeds in the pane center, no anchor yet. Tap+drag
// past the threshold moves it relative from where it stands,
// release leaves it there; a still tap (release under the
// threshold, hold time irrelevant) CONFIRMS the anchor at the
// cursor. Trend repeats: confirm anchor 1, cursor reseeds
// center, drag, tap confirms anchor 2. Pinch zooms with the
// cursor kept and its tail never confirms.
// Desktop (Tony Dec 21 2026): no center seed. The mouse
// cursor IS the anchor: hover moves it absolute, click places
// it, click+hold+move drags the placed anchor absolute, and
// release confirms it; trend anchor 2 repeats the same way.
// X / tool toggle / Escape cancels on both.
//
// Isolation is the point (ADR setup-visuals: the first attempt
// reused cursor/pick ownership and broke cursor/scroll/pinch,
// reverted same day). This machine owns ONLY drawing aim: its
// own cursor object and gesture owner in App.tsx (S.drawAim /
// S.drawG), never S.sticky, S.pickG, glide, or inspect state.
// Pure transitions only: App.tsx owns chart geometry (seed,
// snap, pinch, rendering) and applies the effects these
// return. Generic handlers route to the aim handlers first
// and return while aiming, exactly like the TP/SL pick, so
// normal cursor/scroll code never runs mid-aim and aim code
// never runs outside it.

export type DrawKind = "h" | "t";

// The aim cursor: data-space anchor (snapped integer bar
// slot, future slots included, + RAW price) plus the
// snapped level when within threshold.
// Confirming writes snapPrice ?? price, so a snapped cursor
// anchors exactly on the OHLC+M level it shows.
export interface AimCursor {
  idx: number;
  logical: number;
  time: number;
  price: number;
  snapLabel: string;
  snapPrice: number | null;
}

export interface AimAnchor {
  idx: number;
  price: number;
  time: number;
}

export function aimAnchorOf(cursor: AimCursor): AimAnchor {
  return {
    idx: cursor.idx,
    price: cursor.snapPrice ?? cursor.price,
    time: cursor.time,
  };
}

// After a confirmed anchor: horizontal is done in one, trend
// reseeds for anchor 2, then done.
export function aimNextStage(
  kind: DrawKind,
  stage: 1 | 2,
): "second" | "done" {
  return kind === "t" && stage === 1 ? "second" : "done";
}

export type DrawG =
  | { k: "idle" }
  // Pointer down, under the threshold: still tap/hold.
  // Release CONFIRMS the anchor at the cursor (the tap point
  // itself is never applied: the cursor is the anchor).
  | { k: "pending"; id: number; x0: number; y0: number }
  // Threshold crossed. Origin is the crossing point; the drag
  // re-projects startPrice (RAW cursor price) + startLogical
  // (data space) plus pointer delta on every move, so a
  // refetch autoscale or resize mid-drag cannot move the
  // cursor, and the cursor never jumps to the finger.
  | {
      k: "drag";
      id: number;
      ox: number;
      oy: number;
      startPrice: number;
      startLogical: number;
    }
  // Two fingers: pinch zoom, cursor kept, runs until the
  // last finger lifts (pinch tail never confirms).
  | { k: "pinch" }
  // Desktop press held: the anchor sits at the pointer and
  // follows it absolute until release confirms it. Hover
  // (idle + desktop move) positions it the same way.
  | { k: "desktop"; id: number };

export const DRAW_THRESHOLD_PX = 10;

// The only point filter: finite and not the (0,0) placeholder
// a cancel / synthetic event can carry. No teleport filter: a
// rejected move must never lock out later moves, and release
// coords are never applied at all (drawUpTransition).
export function validDrawPoint(x: number, y: number): boolean {
  return Number.isFinite(x) && Number.isFinite(y) && !(x === 0 && y === 0);
}

export type DrawDownEffect =
  | "pinch" // second finger: begin pinch, cursor kept
  | "pending" // mobile down: wait for tap (confirm) vs drag
  | "place" // desktop down: anchor at the pointer, held
  | "ignore";

export function drawDownTransition(
  g: DrawG,
  ev: {
    id: number;
    touch: boolean;
    button: number;
    x: number;
    y: number;
    pointers: number; // tracked touches incl. this one
    desktop: boolean; // wide viewport: cursor-is-anchor flow
  },
): { g: DrawG; effect: DrawDownEffect } {
  if (ev.touch && ev.pointers >= 2) return { g: { k: "pinch" }, effect: "pinch" };
  if (g.k !== "idle") return { g, effect: "ignore" };
  if (!ev.touch && ev.button !== 0) return { g, effect: "ignore" };
  if (ev.desktop) return { g: { k: "desktop", id: ev.id }, effect: "place" };
  // Mobile: down alone never moves the centered cursor and
  // never confirms; only the release decides.
  return {
    g: { k: "pending", id: ev.id, x0: ev.x, y0: ev.y },
    effect: "pending",
  };
}

export type DrawMoveEffect =
  | "pinch"
  | "relative" // mobile threshold crossed: origin + delta
  | "absolute" // desktop hover / held drag: cursor = pointer
  | "ignore"; // jitter, mobile hover, non-owner

export function drawMoveTransition(
  g: DrawG,
  ev: {
    id: number;
    touch: boolean;
    x: number;
    y: number;
    // Current cursor origin, read only at threshold crossing.
    startPrice: number;
    startLogical: number;
    desktop: boolean;
  },
): { g: DrawG; effect: DrawMoveEffect } {
  if (!validDrawPoint(ev.x, ev.y)) return { g, effect: "ignore" };
  switch (g.k) {
    case "pinch":
      return ev.touch ? { g, effect: "pinch" } : { g, effect: "ignore" };
    case "pending": {
      if (ev.id !== g.id) return { g, effect: "ignore" };
      // Jitter under the threshold never moves the cursor:
      // the tap still confirms where the cursor stands.
      if (Math.hypot(ev.x - g.x0, ev.y - g.y0) <= DRAW_THRESHOLD_PX)
        return { g, effect: "ignore" };
      return {
        g: {
          k: "drag",
          id: g.id,
          ox: ev.x,
          oy: ev.y,
          startPrice: ev.startPrice,
          startLogical: ev.startLogical,
        },
        effect: "relative",
      };
    }
    case "drag":
      if (ev.id !== g.id) return { g, effect: "ignore" };
      return { g, effect: "relative" };
    case "desktop":
      if (!ev.desktop || ev.id !== g.id) return { g, effect: "ignore" };
      return { g, effect: "absolute" };
    case "idle":
      // Desktop hover IS the anchor preview; mobile hover
      // never moves the centered cursor.
      return ev.desktop ? { g, effect: "absolute" } : { g, effect: "ignore" };
  }
}

export type DrawUpEffect =
  | "confirm" // still tap: anchor at the cursor, tap point unused
  | "keep" // drag ended: cursor stands where the drag left it
  | "noop" // cancel before threshold: nothing confirms
  | "pinch-end" // last finger lifted
  | "pinch-tail" // one finger left: still pinching, never a tap
  | "ignore";

export function drawUpTransition(
  g: DrawG,
  ev: {
    id: number;
    type: "pointerup" | "pointercancel";
    pointersLeft: number; // tracked touches after this release
  },
): { g: DrawG; effect: DrawUpEffect } {
  switch (g.k) {
    case "pinch":
      return ev.pointersLeft === 0
        ? { g: { k: "idle" }, effect: "pinch-end" }
        : { g, effect: "pinch-tail" };
    case "pending":
      if (ev.id !== g.id) return { g, effect: "ignore" };
      // Still tap confirms; a cancel (system took the touch)
      // never does. Release coords are never applied.
      return ev.type === "pointercancel"
        ? { g: { k: "idle" }, effect: "noop" }
        : { g: { k: "idle" }, effect: "confirm" };
    case "drag":
      if (ev.id !== g.id) return { g, effect: "ignore" };
      return { g: { k: "idle" }, effect: "keep" };
    case "desktop":
      if (ev.id !== g.id) return { g, effect: "ignore" };
      // Release confirms the placed anchor where the pointer
      // left it; a cancel confirms nothing.
      return ev.type === "pointercancel"
        ? { g: { k: "idle" }, effect: "noop" }
        : { g: { k: "idle" }, effect: "confirm" };
    case "idle":
      return { g, effect: "ignore" };
  }
}
