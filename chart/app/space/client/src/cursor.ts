// Normal (sticky/inspect) cursor gesture decisions, pure so
// device sequences unit-test like pick.ts. App.tsx owns chart
// geometry and applies these; TP/SL pick keeps its own machine
// in pick.ts and never runs through here.
//
// Contract (Tony, Dec 18-19 2026): long-press still places the
// inspect cursor under the finger, drag follows, release stays
// anchored to time+price; with the cursor up, a still tap
// anywhere clears it and tap+move drags it relative from where
// it was left (origin reset at the 10px threshold, never
// jumping to the finger); pinch zooms with the cursor kept,
// including lifting one finger and putting it back down, and
// adding a second finger after a long hold.

// Fractional logical <-> x (Tony Dec 19 2026 video: cursor
// jumps between bars). lightweight-charts 4.2
// coordinateToLogical returns Math.ceil(floatIndex) and
// logicalToCoordinate returns 0 for non-integers, so the old
// "fractional logical" anchor was always an integer and the
// derived cursor x hopped bar-center to bar-center, with
// hover/snap/OHLC/date biased to the NEXT bar. App.tsx now
// interpolates from an integer reference bar + bar spacing:
// these two are exact inverses, so the cursor glides
// continuously and only the hover bar changes, at bar
// centers.
export function logicalAtX(
  x: number,
  refLogical: number,
  refX: number,
  spacing: number,
): number {
  if (!Number.isFinite(spacing) || spacing <= 0) return refLogical;
  return refLogical + (x - refX) / spacing;
}

export function xAtLogical(
  logical: number,
  refLogical: number,
  refX: number,
  spacing: number,
): number {
  if (!Number.isFinite(spacing) || spacing <= 0) return refX;
  return refX + (logical - refLogical) * spacing;
}

// Hover bar for a fractional logical: nearest bar, clamped to
// the data. Changes only when the cursor crosses a bar
// center, never a full bar early the way round(ceil) did.
export function nearestBarIdx(fractional: number, count: number): number {
  if (count <= 0) return 0;
  return Math.max(0, Math.min(count - 1, Math.round(fractional)));
}

// Cursor label placement (same video: snap labels overlap
// OHLC, date labels overlap). The date pill sat IN the
// time-axis row, half-covering tick labels at its edges; it
// now floats just above the axis inside the pane. The snap
// label was bare text at the left edge on the snap line,
// colliding with the OHLC readout when the snap was near the
// top; it is now a pill above the line, flipping below it
// near the top, and hidden when the snap price is off-pane.
// Axis price labels clamp inside the pane height so a label
// at the very top/bottom never spills half over the axis
// tick row.
export function dateLabelTop(paneH: number): number {
  return Math.max(0, paneH - 24);
}

export function snapLabelTop(sy: number, paneH: number): number | null {
  if (sy < -4 || sy > paneH + 4) return null;
  const top = sy < 30 ? sy + 6 : sy - 24;
  return Math.max(2, Math.min(top, Math.max(2, paneH - 20)));
}

export function axisLabelCenterY(y: number, paneH: number): number {
  return Math.max(10, Math.min(y, Math.max(10, paneH - 10)));
}

export interface GlideOrigin {
  // Pointer position at the threshold crossing (client coords);
  // the first glide delta is zero, resume-exact.
  x: number;
  y: number;
  // Cursor origin in DATA space (raw unsnapped price +
  // fractional logical), re-projected to pixels on every move
  // by App.tsx, so a 30s refetch autoscale, resize, or zoom
  // mid-glide cannot jump the cursor the way the old captured
  // pixel origin (sx/sy at touch-down) did.
  startPrice: number;
  startLogical: number;
}

// Relative glide point in chart coords: re-projected cursor
// start + pointer delta from the crossing origin, clamped to
// the pane (price axis and time-axis footer excluded), so the
// cursor can never be dragged into an axis and lost there.
export function relativeGlideChartPoint(
  origin: GlideOrigin,
  startX: number,
  startY: number,
  clientX: number,
  clientY: number,
  paneW: number,
  paneH: number,
): { x: number; y: number } {
  return {
    x: Math.min(Math.max(0, paneW), Math.max(0, startX + (clientX - origin.x))),
    y: Math.min(Math.max(0, paneH), Math.max(0, startY + (clientY - origin.y))),
  };
}

// A tracked touch id with NO gesture owner is a leak from a
// release the wrapper never saw; heal it on the next touch
// down or it reads as a permanent pinch partner. Anything
// with an owner is a live gesture, however old: a pinch tail
// (one finger still down, down state already cleared) and a
// long inspect/glide hold must never heal, or putting the
// lifted finger back down / adding a second finger after a
// >5s hold breaks pinch and eats the cursor gesture. The old
// age-based heal did exactly that.
export function shouldHealStaleTouch(state: {
  pointers: number;
  hasDown: boolean;
  inspecting: boolean;
  dragging: boolean;
  pinching: boolean;
  glideArmed: boolean;
}): boolean {
  return (
    state.pointers > 0 &&
    !state.hasDown &&
    !state.inspecting &&
    !state.dragging &&
    !state.pinching &&
    !state.glideArmed
  );
}

// Long-press placement fires only for the touch that armed it:
// still tracked, still the down owner, never moved past the
// threshold, and nothing else (cursor already up, pinch,
// anchor drag, armed tool, exit pick) owns the gesture. The
// cursor then places at the finger's CURRENT point, not the
// stale touch-down point it may have drifted from.
export function longPressCanPlace(state: {
  ownerId: number;
  downId: number | null;
  moved: boolean;
  tracked: boolean;
  hasSticky: boolean;
  pinching: boolean;
  dragging: boolean;
  armed: boolean;
  exitPicking: boolean;
}): boolean {
  return (
    state.downId === state.ownerId &&
    !state.moved &&
    state.tracked &&
    !state.hasSticky &&
    !state.pinching &&
    !state.dragging &&
    !state.armed &&
    !state.exitPicking
  );
}
