// Centered-cursor gesture state machine (TP/SL pick only,
// Dec 19 2026; ray drawing briefly reused it Dec 20 and was
// reverted same day, tap-to-place again, never enters here).
// Tony: the cursor always exists while picking.
// It seeds centered on pane collapse (blank textbox, price not
// chosen) or at the existing TP/SL price; a still tap anywhere
// is a no-op (never places, never clears, hold time irrelevant);
// only tap+move past the threshold drags it relative from where
// it stands, and only that movement writes the textbox. Typing
// overrides, X cancels/restores prior, check confirms the text.
// Pure transitions only: App.tsx owns chart geometry (snapAt,
// pinch, rendering) and applies the effects these return. The
// cursor itself lives in S.sticky (borrowed sticky cursor);
// this machine only decides who owns the gesture, so generic
// glide/inspect/downRef code never runs while a pick is open.

export type PickG =
  | { k: "idle" }
  // Pointer down, under the 10px threshold: still tap/hold,
  // release is a no-op, cursor and textbox untouched.
  | { k: "pending"; id: number; x0: number; y0: number }
  // Threshold crossed. Origin is the crossing point; the drag
  // re-projects startPrice (RAW sticky price) + startLogical
  // (data space) plus pointer delta on every move, so a refetch
  // autoscale or resize mid-drag cannot move the cursor, and
  // the cursor never jumps to the finger.
  | {
      k: "drag";
      id: number;
      ox: number;
      oy: number;
      startPrice: number;
      startLogical: number;
    }
  // Two fingers: pinch zoom, cursor kept, runs until the
  // last finger lifts (pinch tail never becomes a pick touch).
  | { k: "pinch" };

export const PICK_THRESHOLD_PX = 10;

// The only point filter: finite and not the (0,0) placeholder a
// cancel / synthetic event can carry. No teleport filter: a
// rejected move must never lock out later moves, and release
// coords are never applied at all (pickUpTransition).
export function validPickPoint(x: number, y: number): boolean {
  return Number.isFinite(x) && Number.isFinite(y) && !(x === 0 && y === 0);
}

export function clampToPaneCoords(
  x: number,
  y: number,
  paneW: number,
  paneH: number,
): { x: number; y: number } {
  return {
    x: Math.min(Math.max(0, paneW), Math.max(0, x)),
    y: Math.min(Math.max(0, paneH), Math.max(0, y)),
  };
}

// Nearest OHLC+M level within threshold px of y, unless free
// (Shift/Ctrl/magnet off). Levels carry their screen y.
export function snapLevel(
  levels: { label: string; price: number; y: number }[],
  y: number,
  thresholdPx: number,
  free: boolean,
): { snapPrice: number | null; snapLabel: string } {
  if (free) return { snapPrice: null, snapLabel: "" };
  let best: { label: string; price: number } | null = null;
  let bd = Infinity;
  for (const lv of levels) {
    const d = Math.abs(lv.y - y);
    if (d < bd) {
      bd = d;
      best = lv;
    }
  }
  return best && bd < thresholdPx
    ? { snapPrice: best.price, snapLabel: best.label }
    : { snapPrice: null, snapLabel: "" };
}

// TP/SL left label while picking/moving (Tony Dec 21 2026,
// core render() tpSlPickLabel is the canonical shape; this is
// the Space port): "TP +2.9% H" / "SL -1.2%" / "TP". Percent
// is direction-adjusted from the entry reference (fill when
// live, else the entry line priced at the latest bar, line-
// limit buffer applied), one decimal max (+3% not +3.0%,
// zero unsigned). Snap letter (OHLC+M) only when snapped.
// Percent only once a price is chosen (seeded/moved/typed):
// the centered blank cursor has chosen nothing, so its center
// price must not invent a percentage.
export function fmtPctFromEntry(
  price: number,
  entryRef: number | null,
  direction: string,
): string | null {
  if (!(price > 0) || entryRef === null || !(entryRef > 0)) return null;
  let pct = (price / entryRef - 1) * 100;
  if (direction === "short") pct = -pct;
  const rounded = Math.round(pct * 10) / 10;
  if (rounded === 0) return "0%";
  const text = Number.isInteger(rounded)
    ? String(Math.abs(rounded))
    : Math.abs(rounded).toFixed(1);
  return `${rounded > 0 ? "+" : "-"}${text}%`;
}

export function tpSlPickLabel(
  field: "tp" | "sl",
  price: number,
  entryRef: number | null,
  direction: string,
  snapLabel: string,
  chosen: boolean,
): string {
  const parts = [field.toUpperCase()];
  if (chosen) {
    const pct = fmtPctFromEntry(price, entryRef, direction);
    if (pct) parts.push(pct);
  }
  if (/^[OHLCM]$/.test(snapLabel)) parts.push(snapLabel);
  return parts.join(" ");
}

export type PickDownEffect =
  | "pinch" // second finger: begin pinch, cursor kept
  | "pending" // pointer down: wait for tap (no-op) vs drag
  | "ignore";

export function pickDownTransition(
  g: PickG,
  ev: {
    id: number;
    touch: boolean;
    button: number;
    x: number;
    y: number;
    pointers: number; // tracked touches incl. this one
  },
): { g: PickG; effect: PickDownEffect } {
  if (ev.touch && ev.pointers >= 2) return { g: { k: "pinch" }, effect: "pinch" };
  if (g.k !== "idle") return { g, effect: "ignore" };
  if (!ev.touch && ev.button !== 0) return { g, effect: "ignore" };
  // Touch and mouse alike: down alone never moves the cursor
  // or writes the textbox.
  return {
    g: { k: "pending", id: ev.id, x0: ev.x, y0: ev.y },
    effect: "pending",
  };
}

export type PickMoveEffect =
  | "pinch"
  | "relative" // threshold crossed: data-space origin + delta
  | "ignore"; // jitter, hover, non-owner: cursor untouched

export function pickMoveTransition(
  g: PickG,
  ev: {
    id: number;
    touch: boolean;
    x: number;
    y: number;
    // Current cursor origin, read only at threshold crossing.
    startPrice: number;
    startLogical: number;
  },
): { g: PickG; effect: PickMoveEffect } {
  if (!validPickPoint(ev.x, ev.y)) return { g, effect: "ignore" };
  switch (g.k) {
    case "pinch":
      return ev.touch ? { g, effect: "pinch" } : { g, effect: "ignore" };
    case "pending": {
      if (ev.id !== g.id) return { g, effect: "ignore" };
      // Jitter under the threshold never moves the cursor:
      // hold duration/drift cannot write a price.
      if (Math.hypot(ev.x - g.x0, ev.y - g.y0) <= PICK_THRESHOLD_PX)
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
    case "idle":
      // Hover never previews or moves the centered cursor.
      return { g, effect: "ignore" };
  }
}

export type PickUpEffect =
  | "noop" // still tap/hold/cancel before threshold: nothing changes
  | "keep" // drag ended: last move result stands
  | "pinch-end" // last finger lifted
  | "pinch-tail" // one finger left: still pinching, never a tap
  | "ignore";

export function pickUpTransition(
  g: PickG,
  ev: {
    id: number;
    type: "pointerup" | "pointercancel";
    pointersLeft: number; // tracked touches after this release
  },
): { g: PickG; effect: PickUpEffect } {
  switch (g.k) {
    case "pinch":
      return ev.pointersLeft === 0
        ? { g: { k: "idle" }, effect: "pinch-end" }
        : { g, effect: "pinch-tail" };
    case "pending":
      if (ev.id !== g.id) return { g, effect: "ignore" };
      // Still tap is a no-op: no place, no clear. Release
      // coords are never applied in any branch.
      return { g: { k: "idle" }, effect: "noop" };
    case "drag":
      if (ev.id !== g.id) return { g, effect: "ignore" };
      return { g: { k: "idle" }, effect: "keep" };
    case "idle":
      return { g, effect: "ignore" };
  }
}
