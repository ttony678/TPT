// On-screen gesture debug log helpers (Tony Dec 19 2026):
// pure formatting / throttling / capping / per-finger gesture
// tracking so the log behavior unit-tests like cursor.ts and
// pick.ts. App.tsx owns the state snapshot text; nothing here
// touches gesture logic. Logging only, never behavior.
//
// "Log everything" (Tony Dec 19 2026): tap duration, dragging,
// finger locations. Touch/drag streams log every event (no
// throttle); only mouse hover / range / scroll streams stay
// throttled, and those report how many lines were suppressed
// so nothing is silently sampled out. The cap holds a full
// repro at full rate: pointer + raw touch at ~120 lines/s
// combined is ~25s of gesture before the oldest drops.
import { LONG_PRESS_MS } from "./gesture";

export const DEBUG_LOG_CAP = 3000;
export const DEBUG_MOVE_MS = 120;

// Config-flag gate (Tony Dec 19 2026, flag in config.ts):
// the log exists only when the flag is on, or for one load
// with ?debug=1 / legacy ?pickdebug=1 in the URL. Off means
// no pill, no panel, no recording; a persisted toggle from
// an earlier session cannot resurrect it.
export function resolveDebugLogEnabled(
  flag: boolean,
  search: string,
): boolean {
  if (flag) return true;
  const q = new URLSearchParams(search);
  return q.get("debug") === "1" || q.get("pickdebug") === "1";
}

// Append one line, dropping the oldest past the cap so a long
// video session cannot grow the buffer (or copy payload)
// without bound.
export function appendDebugLine(
  lines: string[],
  line: string,
  cap = DEBUG_LOG_CAP,
): string[] {
  const next = [...lines, line];
  return next.length > cap ? next.slice(next.length - cap) : next;
}

// Throttled streams (mouse hover, visible range, window
// scroll) log at most one line per interval per key; touch,
// drag, and state transitions bypass this in App.tsx.
export function shouldLogThrottled(
  lastAt: number | undefined,
  now: number,
  intervalMs = DEBUG_MOVE_MS,
): boolean {
  return lastAt === undefined || now - lastAt >= intervalMs;
}

// Compact number for log lines: integers stay integers,
// prices/logicals keep enough digits to spot a jump, null /
// non-finite read as "-" instead of NaN noise.
export function fmtDebugNum(
  value: number | null | undefined,
  digits = 4,
): string {
  if (value === null || value === undefined || !Number.isFinite(value))
    return "-";
  if (Number.isInteger(value)) return String(value);
  return String(Number(value.toFixed(digits)));
}

export function fmtDebugXY(
  x: number | null | undefined,
  y: number | null | undefined,
): string {
  return `${fmtDebugNum(x, 0)},${fmtDebugNum(y, 0)}`;
}

// Wall-clock stamp with milliseconds, so a log line can be
// matched to the moment in Tony's screen recording.
export function fmtDebugClock(date: Date): string {
  const pad = (n: number, w = 2) => String(n).padStart(w, "0");
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}

// Every active finger with its location: "1@120,340+2@200,300".
// Empty reads "-" so the snapshot shape never changes.
export function fmtDebugPointList(
  points: { id: number; x: number; y: number }[],
): string {
  if (points.length === 0) return "-";
  return points.map((p) => `${p.id}@${fmtDebugXY(p.x, p.y)}`).join("+");
}

// Per-pointer gesture record for the release summary: how
// long the tap/hold/drag lasted, how far the finger traveled
// (straight-line, total path, max excursion from touch-down),
// and how many move events it produced. Tracked for EVERY
// pointer (chart, context bar, second finger, mouse), not
// just the gesture owner, so a tap the app ignored still
// shows its duration and locations.
export interface DebugGesture {
  id: number;
  type: string;
  startAt: number;
  lastAt: number;
  startX: number;
  startY: number;
  lastX: number;
  lastY: number;
  moves: number;
  path: number;
  maxDist: number;
}

export function startDebugGesture(
  id: number,
  type: string,
  x: number,
  y: number,
  at: number,
): DebugGesture {
  return {
    id,
    type,
    startAt: at,
    lastAt: at,
    startX: x,
    startY: y,
    lastX: x,
    lastY: y,
    moves: 0,
    path: 0,
    maxDist: 0,
  };
}

export function moveDebugGesture(
  g: DebugGesture,
  x: number,
  y: number,
  at: number,
): DebugGesture {
  return {
    ...g,
    lastAt: at,
    lastX: x,
    lastY: y,
    moves: g.moves + 1,
    path: g.path + Math.hypot(x - g.lastX, y - g.lastY),
    maxDist: Math.max(g.maxDist, Math.hypot(x - g.startX, y - g.startY)),
  };
}

// Same thresholds the app itself uses: >10px is a drag (glide
// / pick threshold), >=450ms still is a hold (long-press).
export function debugGestureKind(heldMs: number, maxDist: number): string {
  if (maxDist > 10)
    return heldMs >= LONG_PRESS_MS ? "hold-drag" : "drag";
  return heldMs >= LONG_PRESS_MS ? "hold" : "tap";
}

// One-line release summary, e.g.
// "id=3 touch held=612ms kind=hold-drag moves=41
//  from=120,340 to=180,300 travel=72px path=95px maxd=80px"
export function fmtDebugGestureSummary(
  g: DebugGesture,
  endX: number,
  endY: number,
  endAt: number,
): string {
  const held = Math.max(0, endAt - g.startAt);
  const travel = Math.hypot(endX - g.startX, endY - g.startY);
  const maxDist = Math.max(g.maxDist, travel);
  const path = g.path + Math.hypot(endX - g.lastX, endY - g.lastY);
  return [
    `id=${g.id} ${g.type}`,
    `held=${held}ms`,
    `kind=${debugGestureKind(held, maxDist)}`,
    `moves=${g.moves}`,
    `from=${fmtDebugXY(g.startX, g.startY)}`,
    `to=${fmtDebugXY(endX, endY)}`,
    `travel=${fmtDebugNum(travel, 0)}px`,
    `path=${fmtDebugNum(path, 0)}px`,
    `maxd=${fmtDebugNum(maxDist, 0)}px`,
  ].join(" ");
}
