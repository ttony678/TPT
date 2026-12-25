// Shared gesture math (Epic 5 reuse): one pinch/zoom
// calculation, one snap-to-price helper, one chart lock and
// one set of timing values, instead of a copy per pane/path.
// Pure functions only; callers own chart geometry and state.
// Behavior is characterization-pinned in gesture.test.ts:
// each caller's free-snap rule (Ctrl only, Ctrl+Shift,
// Ctrl+Shift+magnet) stays at the call site, passed in.

import { snapLevel } from "./pick";

// ---- Timing (5.3) ----
// Long-press inspect threshold: still this long = hold, not
// tap. Main pane, RSI pane and debug classification share it.
export const LONG_PRESS_MS = 450;

// ---- Chart lock (5.3) ----
// While a gesture owns the touch, the library must not scroll
// or scale under it. applyBaseline() in App.tsx restores the
// baseline options when the gesture ends.
export const CHART_LOCK_OPTIONS = {
  handleScroll: false,
  handleScale: false,
} as const;

// ---- Zoom bounds + pinch (5.1) ----
// Visible width in bars, clamped 4..500 everywhere (pinch,
// wheel, keyboard, range repair).
export const MIN_ZOOM_BARS = 4;
export const MAX_ZOOM_BARS = 500;
export function clampZoomWidth(width: number): number {
  return Math.max(MIN_ZOOM_BARS, Math.min(MAX_ZOOM_BARS, width));
}

// Fingers closer than this do not start or move a pinch.
export const PINCH_MIN_DIST_PX = 24;

export interface PinchState {
  dist: number;
  midX: number;
  from: number;
  width: number;
  anchor: number;
  frac: number;
}

// Capture both fingers + visible range so moves scale width
// by startDist/dist (1:1 finger tracking) around the anchor
// bar under the midpoint. anchor is the fractional logical
// index under the midpoint (caller resolves geometry; pass
// the range center when it cannot).
export function pinchBegin(
  p0: { x: number; y: number },
  p1: { x: number; y: number },
  range: { from: number; to: number },
  anchor: number,
): PinchState {
  const width = range.to - range.from;
  return {
    dist: Math.max(PINCH_MIN_DIST_PX, Math.hypot(p1.x - p0.x, p1.y - p0.y)),
    midX: (p0.x + p1.x) / 2,
    from: range.from,
    width,
    anchor,
    frac: (anchor - range.from) / width,
  };
}

// History prepend during an active pinch: every loaded bar's
// logical index moves right by the added count. The chart
// range is shifted by the dataset effect, so the pinch's
// captured anchor/from must shift too; otherwise the next
// pinch move reapplies pre-prepend logical indexes and the
// view jumps into the past by roughly the chunk size.
export function shiftPinchByAdded<T extends PinchState>(
  pinch: T,
  added: number,
): T {
  if (added === 0) return pinch;
  return {
    ...pinch,
    from: pinch.from + added,
    anchor: pinch.anchor + added,
  };
}

// Visible range for the fingers' current distance/midpoint,
// or null when the fingers are too close to read (caller
// keeps the previous range).
export function pinchRange(
  pinch: PinchState,
  dist: number,
  midX: number,
  paneW: number,
): { from: number; to: number } | null {
  if (dist < PINCH_MIN_DIST_PX) return null;
  const nw = clampZoomWidth((pinch.width * pinch.dist) / dist);
  const frac = pinch.frac + (midX - pinch.midX) / paneW;
  const from = pinch.anchor - frac * nw;
  return { from, to: from + nw };
}

// ---- Snap to price (5.2) ----
// OHLC+M levels of one candle, in the order every snap copy
// used (ties keep the earliest level).
export function ohlcLevels(candle: {
  open: number;
  high: number;
  low: number;
  close: number;
}): [string, number][] {
  return [
    ["O", candle.open],
    ["H", candle.high],
    ["L", candle.low],
    ["C", candle.close],
    ["M", (candle.open + candle.close) / 2],
  ];
}

export const SNAP_TOUCH_PX = 24;
export const SNAP_MOUSE_PX = 14;

// Nearest OHLC+M level within 24px (touch) / 14px (mouse) of
// y, unless free. Levels carry their screen y; a level whose
// y is null (off-scale) never snaps. free is the caller's
// rule: anchorAt/updateCursorAt pass Ctrl only, aim passes
// Ctrl+Shift, TP/SL pick passes Ctrl+Shift+magnet.
export function snapToLevels(
  levels: { label: string; price: number; y: number | null }[],
  y: number,
  touch: boolean,
  free: boolean,
): { snapPrice: number | null; snapLabel: string } {
  return snapLevel(
    levels.filter(
      (lv): lv is { label: string; price: number; y: number } =>
        lv.y !== null,
    ),
    y,
    touch ? SNAP_TOUCH_PX : SNAP_MOUSE_PX,
    free,
  );
}

// Levels of a candle projected to screen y through the
// caller's price scale (null when off-scale).
export function ohlcLevelsAtY(
  candle: { open: number; high: number; low: number; close: number },
  priceToY: (price: number) => number | null,
): { label: string; price: number; y: number | null }[] {
  return ohlcLevels(candle).map(([label, price]) => ({
    label,
    price,
    y: priceToY(price),
  }));
}

// ---- Touch owner (5.5, first slice) ----
// One owner per touch on release: picking, then drawing aim,
// then inspecting, ray drag, anchor drag, pinch, generic.
// The flags are the exact branch conditions App.tsx used
// inline (owner/last-finger and pointer-match rules stay at
// the call site); this only fixes the priority order in one
// tested place. Later slices move each owner's cleanup
// behind the same resolution, one gesture per commit.
export type PointerUpOwner =
  | "picking"
  | "drawing"
  | "inspecting"
  | "ray-drag"
  | "anchor-drag"
  | "pinch"
  | "generic";

export function resolvePointerUpOwner(flags: {
  pricePick: boolean;
  drawAim: boolean;
  inspectingRelease: boolean;
  rayDragRelease: boolean;
  anchorDragRelease: boolean;
  pinching: boolean;
}): PointerUpOwner {
  if (flags.pricePick) return "picking";
  if (flags.drawAim) return "drawing";
  if (flags.inspectingRelease) return "inspecting";
  if (flags.rayDragRelease) return "ray-drag";
  if (flags.anchorDragRelease) return "anchor-drag";
  if (flags.pinching) return "pinch";
  return "generic";
}
