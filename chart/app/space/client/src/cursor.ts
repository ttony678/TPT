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
//
// Horizontal snap + future projection (Tony, Dec 23 2026,
// superseding the Dec 19 free-horizontal glide): like
// TradingView, every cursor (inspect/sticky, mouse hover,
// drawing aim, TP/SL pick) snaps horizontally to the CENTER
// of a bar slot, so its logical is always an integer and its
// date is that bar's start. Bar slots continue past the live
// bar for FUTURE_BARS bars: scrolling right projects the
// trend/rays/FVG into dated future space and the cursor can
// stand on a future bar (date pill shows its start, OHLC
// readout blanks, no OHLC+M price snap, there is no candle).
// Vertical stays free except the existing OHLC+M snap.

// Fractional logical <-> x (Tony Dec 19 2026 video: cursor
// jumps between bars). lightweight-charts 4.2
// coordinateToLogical returns Math.ceil(floatIndex) and
// logicalToCoordinate returns 0 for non-integers, so the old
// "fractional logical" anchor was always an integer and the
// derived cursor x hopped bar-center to bar-center, with
// hover/snap/OHLC/date biased to the NEXT bar. App.tsx
// interpolates a TRUE fractional logical from an integer
// reference bar + bar spacing (these two are exact inverses),
// then snapBarIdx rounds it to the nearest bar center: the
// Dec 23 horizontal snap, unbiased (changes at bar midpoints,
// never a full bar early the way round(ceil) did).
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

// Future bar slots past the live bar (Tony Dec 23 2026
// projection): 500 = the max visible width, one full
// zoomed-out screen of dated future. App.tsx feeds these as
// whitespace points on a separate invisible series (the
// candle series itself cannot carry them: the 1s tick
// series.update(live) throws when a later point exists), so
// the time axis, grid, and library scroll all extend into
// the future while candle logical indexes stay put.
export const FUTURE_BARS = 500;

// Snapped bar slot for a fractional logical: nearest bar
// center, clamped to [first bar, last future bar]. The
// cursor's logical is always this integer; an idx >= count
// is a future bar with no candle (epochAtBarIdx dates it).
export function snapBarIdx(fractional: number, count: number): number {
  if (count <= 0) return 0;
  return Math.max(
    0,
    Math.min(count - 1 + FUTURE_BARS, Math.round(fractional)),
  );
}

// Bar-start epoch for a snapped idx: the loaded candle's own
// epoch inside the data, extrapolated by timeframe steps
// past the live bar (future slots) or before the first bar.
export function epochAtBarIdx(
  epochs: readonly number[],
  idx: number,
  tfSecs: number,
): number {
  const n = epochs.length;
  if (n === 0) return 0;
  const real = epochs[idx];
  if (real !== undefined) return real;
  const last = epochs[n - 1] ?? 0;
  if (idx >= n) return last + (idx - (n - 1)) * tfSecs;
  const first = epochs[0] ?? last;
  return first + idx * tfSecs;
}

// Snapped idx for an epoch past the live bar (a future
// drawing anchor / cursor time remapped after a refetch or
// TF switch), or null when the epoch is inside the loaded
// data and the caller should nearest-match a real candle.
export function futureIdxAtEpoch(
  epochs: readonly number[],
  epoch: number,
  tfSecs: number,
): number | null {
  const n = epochs.length;
  const last = epochs[n - 1];
  if (n === 0 || last === undefined || epoch <= last) return null;
  return Math.min(
    n - 1 + FUTURE_BARS,
    n - 1 + Math.round((epoch - last) / tfSecs),
  );
}

// Whitespace times for the future slots, in the live bar's
// own time format (epoch seconds intraday, ISO date string
// for 1d/1w, matching core candles()): strictly increasing
// timeframe steps from the live bar start, so the library
// tick marks land on real future bar starts.
export function futureBarTimes(
  lastTime: number | string,
  lastEpoch: number,
  tfSecs: number,
  count: number = FUTURE_BARS,
): (number | string)[] {
  const out: (number | string)[] = [];
  for (let k = 1; k <= count; k++) {
    const epoch = lastEpoch + k * tfSecs;
    out.push(
      typeof lastTime === "string"
        ? new Date(epoch * 1000).toISOString().slice(0, 10)
        : epoch,
    );
  }
  return out;
}

// Bar-start label for a snapped bar slot, real or future
// (Dec 23 2026; shared Dec 25 2026 after the RSI pane's
// library crosshair label showed date only, losing the bar
// hour): intraday TFs read PT with the start time, 1d/1w
// read the UTC date only, matching core candle times
// (epoch intraday, ISO date daily/weekly).
const barFormatters: Record<string, Intl.DateTimeFormat> = {};
export function barLabel(epoch: number, tf: string): string {
  const intraday = tf !== "1d" && tf !== "1w";
  const tz = intraday ? "America/Los_Angeles" : "UTC";
  const parts: Record<string, string> = {};
  (barFormatters[tz] ??= new Intl.DateTimeFormat("en-US", {
    timeZone: tz,
    weekday: "short",
    day: "2-digit",
    month: "short",
    year: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
  }))
    .formatToParts(new Date(epoch * 1000))
    .forEach((x) => {
      parts[x.type] = x.value;
    });
  let base = `${parts.weekday} ${parts.day} ${parts.month} '${parts.year}`;
  if (intraday) {
    base += ` ${parts.hour}${parts.minute === "00" ? "" : `:${parts.minute}`} ${parts.dayPeriod}`;
  }
  return base;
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
  // snapped integer logical), re-projected to pixels on every move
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

// Touch census reconciliation (Dec 25 2026, phantom finger fix):
// TouchEvent.touches is ground truth for which fingers are down.
// staleTouchIds compares tracked touch ids against the live census
// and returns the ids to evict. Mouse/pen ids are never in the
// touchIds set, so they are never evicted.
export function staleTouchIds(
  trackedTouchIds: ReadonlySet<number>,
  liveTouchIds: ReadonlySet<number>,
): number[] {
  const stale: number[] = [];
  for (const id of trackedTouchIds) {
    if (!liveTouchIds.has(id)) stale.push(id);
  }
  return stale;
}

// Decision helper: what to do after evicting stale touch ids.
// Returns which owner states to clear based on what was stale.
export function reconcileDecision(state: {
  staleIds: readonly number[];
  pinching: boolean;
  pinchIds: readonly number[] | null;
  downId: number | null;
  remainingPointers: number;
}): {
  endPinch: boolean;
  clearDown: boolean;
  allGone: boolean;
} {
  const { staleIds, pinching, pinchIds, downId, remainingPointers } = state;
  const staleSet = new Set(staleIds);
  const endPinch =
    pinching &&
    pinchIds !== null &&
    pinchIds.some((id) => staleSet.has(id));
  const clearDown = downId !== null && staleSet.has(downId);
  const allGone = remainingPointers === 0;
  return { endPinch, clearDown, allGone };
}

// Edge-origin diagnostic: a touch starting within ~20px of the
// left viewport edge is in the iOS system gesture zone.
export function isEdgeOrigin(x: number, threshold = 20): boolean {
  return x < threshold;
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
