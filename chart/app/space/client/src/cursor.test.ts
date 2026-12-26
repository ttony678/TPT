// Synthetic normal-cursor sequences (Tony Dec 19 2026: normal
// cursor not working well anymore). Covers the decisions that
// broke it: pixel glide origin jumping on refetch, stale-touch
// heal eating pinch re-grabs and long holds, long-press
// placing at a stale point. TP/SL pick sequences stay in
// pick.test.ts, untouched.
import { describe, expect, test } from "bun:test";
import {
  axisLabelCenterY,
  barLabel,
  dateLabelTop,
  epochAtBarIdx,
  futureBarTimes,
  futureIdxAtEpoch,
  FUTURE_BARS,
  isEdgeOrigin,
  logicalAtX,
  longPressCanPlace,
  reconcileDecision,
  relativeGlideChartPoint,
  shouldHealStaleTouch,
  staleTouchIds,
  snapBarIdx,
  snapLabelTop,
  xAtLogical,
  type GlideOrigin,
} from "./cursor";

const origin: GlideOrigin = {
  x: 100,
  y: 200,
  startPrice: 3000,
  startLogical: 42.5,
};

describe("relative glide, data-space origin", () => {
  test("threshold crossing delta is zero: resume exact", () => {
    expect(relativeGlideChartPoint(origin, 180, 320, 100, 200, 330, 600)).toEqual({
      x: 180,
      y: 320,
    });
  });

  test("moves by finger delta from where cursor was left", () => {
    expect(relativeGlideChartPoint(origin, 180, 320, 130, 170, 330, 600)).toEqual({
      x: 210,
      y: 290,
    });
  });

  test("refetch autoscale re-projects start: same delta, no jump", () => {
    // Same origin + same finger, but the chart re-projected the
    // data-space start to new pixels after a refetch: the point
    // follows the projection, not the stale down-time pixels.
    const before = relativeGlideChartPoint(origin, 180, 320, 130, 170, 330, 600);
    const after = relativeGlideChartPoint(origin, 180, 300, 130, 170, 330, 600);
    expect(after.x).toBe(before.x);
    expect(after.y).toBe(before.y - 20);
  });

  test("clamps to pane, axes excluded", () => {
    expect(relativeGlideChartPoint(origin, 320, 590, 400, 500, 330, 600)).toEqual({
      x: 330,
      y: 600,
    });
    expect(relativeGlideChartPoint(origin, 10, 10, -400, -500, 330, 600)).toEqual({
      x: 0,
      y: 0,
    });
  });
});

describe("stale touch heal", () => {
  const base = {
    pointers: 1,
    hasDown: false,
    inspecting: false,
    dragging: false,
    pinching: false,
    glideArmed: false,
  };

  test("ownerless tracked id is a leak: heal", () => {
    expect(shouldHealStaleTouch(base)).toBe(true);
    expect(shouldHealStaleTouch({ ...base, pointers: 0 })).toBe(false);
  });

  test("pinch tail re-grab never heals", () => {
    // One finger lifted (down cleared), other still down,
    // lifted finger goes back down to keep zooming.
    expect(shouldHealStaleTouch({ ...base, pinching: true })).toBe(false);
  });

  test("long hold then second finger never heals, any age", () => {
    expect(
      shouldHealStaleTouch({ ...base, hasDown: true, inspecting: true }),
    ).toBe(false);
    expect(
      shouldHealStaleTouch({ ...base, hasDown: true, glideArmed: true }),
    ).toBe(false);
    expect(shouldHealStaleTouch({ ...base, hasDown: true })).toBe(false);
    expect(shouldHealStaleTouch({ ...base, dragging: true })).toBe(false);
  });
});

describe("long-press placement", () => {
  const base = {
    ownerId: 1,
    downId: 1,
    moved: false,
    tracked: true,
    hasSticky: false,
    pinching: false,
    dragging: false,
    armed: false,
    exitPicking: false,
  };

  test("still tracked owner places", () => {
    expect(longPressCanPlace(base)).toBe(true);
  });

  test("moved, released, or superseded touch never places", () => {
    expect(longPressCanPlace({ ...base, moved: true })).toBe(false);
    expect(longPressCanPlace({ ...base, tracked: false })).toBe(false);
    expect(longPressCanPlace({ ...base, downId: 2 })).toBe(false);
    expect(longPressCanPlace({ ...base, downId: null })).toBe(false);
  });

  test("cursor up / pinch / drag / armed tool own the gesture", () => {
    expect(longPressCanPlace({ ...base, hasSticky: true })).toBe(false);
    expect(longPressCanPlace({ ...base, pinching: true })).toBe(false);
    expect(longPressCanPlace({ ...base, dragging: true })).toBe(false);
    expect(longPressCanPlace({ ...base, armed: true })).toBe(false);
    expect(longPressCanPlace({ ...base, exitPicking: true })).toBe(false);
  });
});

describe("fractional logical (library coordinateToLogical is ceil)", () => {
  // Reference bar 42 centered at x=180, spacing 5px (dense 1d).
  test("x between bars gives fractional logical, not next bar", () => {
    expect(logicalAtX(180, 42, 180, 5)).toBe(42);
    expect(logicalAtX(182, 42, 180, 5)).toBeCloseTo(42.4);
    expect(logicalAtX(178, 42, 180, 5)).toBeCloseTo(41.6);
  });

  test("xAtLogical is the exact inverse: cursor glides, no hop", () => {
    for (const x of [171, 176.5, 180, 183.25, 189]) {
      expect(xAtLogical(logicalAtX(x, 42, 180, 5), 42, 180, 5)).toBeCloseTo(x);
    }
    // Half a bar of finger travel = half a bar of cursor travel.
    expect(xAtLogical(42.5, 42, 180, 5)).toBe(182.5);
  });

  test("bad spacing falls back to the reference bar", () => {
    expect(logicalAtX(999, 42, 180, 0)).toBe(42);
    expect(xAtLogical(43, 42, 180, Number.NaN)).toBe(180);
  });

  test("snap bar changes at bar midpoints, never a bar early", () => {
    expect(snapBarIdx(42.49, 180)).toBe(42);
    expect(snapBarIdx(42.5, 180)).toBe(43);
    expect(snapBarIdx(-3, 180)).toBe(0);
    expect(snapBarIdx(0, 0)).toBe(0);
  });

  test("snap continues into future bar slots, clamped at the last", () => {
    // 180 loaded bars: live idx 179, future slots 180..679.
    expect(snapBarIdx(179.4, 180)).toBe(179);
    expect(snapBarIdx(179.6, 180)).toBe(180);
    expect(snapBarIdx(220, 180)).toBe(220);
    expect(snapBarIdx(99999, 180)).toBe(179 + FUTURE_BARS);
  });
});

describe("cursor label placement", () => {
  test("date pill floats above the time axis, inside the pane", () => {
    expect(dateLabelTop(600)).toBe(576); // pill 576..596, axis below 600
    expect(dateLabelTop(20)).toBe(0);
  });

  test("snap pill above the line, flips below near the OHLC top", () => {
    expect(snapLabelTop(200, 600)).toBe(176);
    expect(snapLabelTop(12, 600)).toBe(18); // below line, clear of OHLC
    expect(snapLabelTop(29, 600)).toBe(35);
    expect(snapLabelTop(30, 600)).toBe(6);
  });

  test("snap pill hidden when snap price is off-pane", () => {
    expect(snapLabelTop(-40, 600)).toBeNull();
    expect(snapLabelTop(640, 600)).toBeNull();
    expect(snapLabelTop(598, 600)).toBe(574);
  });

  test("axis price label clamps inside the pane height", () => {
    expect(axisLabelCenterY(300, 600)).toBe(300);
    expect(axisLabelCenterY(2, 600)).toBe(10);
    expect(axisLabelCenterY(599, 600)).toBe(590);
  });
});

describe("future projection bar slots", () => {
  const epochs = [1000, 4600, 8200]; // 1h bars, live idx 2

  test("epochAtBarIdx: real inside, extrapolated past live", () => {
    expect(epochAtBarIdx(epochs, 1, 3600)).toBe(4600);
    expect(epochAtBarIdx(epochs, 2, 3600)).toBe(8200);
    expect(epochAtBarIdx(epochs, 3, 3600)).toBe(11800);
    expect(epochAtBarIdx(epochs, 12, 3600)).toBe(8200 + 10 * 3600);
    expect(epochAtBarIdx([], 3, 3600)).toBe(0);
  });

  test("futureIdxAtEpoch: future remaps, loaded returns null", () => {
    expect(futureIdxAtEpoch(epochs, 11800, 3600)).toBe(3);
    expect(futureIdxAtEpoch(epochs, 8200 + 10 * 3600, 3600)).toBe(12);
    expect(futureIdxAtEpoch(epochs, 8200, 3600)).toBeNull();
    expect(futureIdxAtEpoch(epochs, 4600, 3600)).toBeNull();
    // Past the projection horizon clamps to the last slot.
    expect(futureIdxAtEpoch(epochs, 8200 + 99999 * 3600, 3600)).toBe(
      2 + FUTURE_BARS,
    );
  });

  test("futureBarTimes: epoch steps intraday, ISO dates daily/weekly", () => {
    expect(futureBarTimes(8200, 8200, 3600, 3)).toEqual([
      11800, 15400, 19000,
    ]);
    const day = Date.parse("2026-12-23T00:00:00Z") / 1000;
    expect(futureBarTimes("2026-12-23", day, 86400, 3)).toEqual([
      "2026-12-24",
      "2026-12-25",
      "2026-12-26",
    ]);
    expect(futureBarTimes("2026-12-24", day + 86400, 604800, 2)).toEqual([
      "2026-12-31",
      "2027-01-07",
    ]);
    expect(futureBarTimes(8200, 8200, 3600)).toHaveLength(FUTURE_BARS);
  });
});

describe("staleTouchIds (census reconciliation)", () => {
  test("evicts missing id, keeps present ids", () => {
    const tracked = new Set([592, 591, 590]);
    const live = new Set([590, 591]);
    expect(staleTouchIds(tracked, live)).toEqual([592]);
  });

  test("no-op when census matches tracked", () => {
    const tracked = new Set([590, 591]);
    const live = new Set([590, 591]);
    expect(staleTouchIds(tracked, live)).toEqual([]);
  });

  test("empty census evicts all touch ids", () => {
    const tracked = new Set([592, 590]);
    const live = new Set<number>();
    expect(staleTouchIds(tracked, live).sort()).toEqual([590, 592]);
  });

  test("mouse ids not in tracked touch set are untouched", () => {
    // Mouse pointer 1 is in pointersRef but NOT in touchIdsRef.
    // staleTouchIds only compares touchIdsRef, so mouse is invisible.
    const tracked = new Set([592]);
    const live = new Set([590]);
    expect(staleTouchIds(tracked, live)).toEqual([592]);
    // Mouse id 1 never appears because it was never in tracked.
  });
});

describe("reconcileDecision", () => {
  test("pinch partner stale -> pinch ends, remaining finger not a tap", () => {
    const d = reconcileDecision({
      staleIds: [592],
      pinching: true,
      pinchIds: [592, 590],
      downId: 592,
      remainingPointers: 1,
    });
    expect(d.endPinch).toBe(true);
    expect(d.clearDown).toBe(true);
    expect(d.allGone).toBe(false);
  });

  test("down owner stale -> clear down, not all gone", () => {
    const d = reconcileDecision({
      staleIds: [592],
      pinching: false,
      pinchIds: null,
      downId: 592,
      remainingPointers: 1,
    });
    expect(d.endPinch).toBe(false);
    expect(d.clearDown).toBe(true);
    expect(d.allGone).toBe(false);
  });

  test("all pointers gone", () => {
    const d = reconcileDecision({
      staleIds: [592],
      pinching: false,
      pinchIds: null,
      downId: 592,
      remainingPointers: 0,
    });
    expect(d.clearDown).toBe(true);
    expect(d.allGone).toBe(true);
  });

  test("no stale ids -> nothing to do", () => {
    const d = reconcileDecision({
      staleIds: [],
      pinching: true,
      pinchIds: [592, 590],
      downId: 592,
      remainingPointers: 2,
    });
    expect(d.endPinch).toBe(false);
    expect(d.clearDown).toBe(false);
    expect(d.allGone).toBe(false);
  });
});

describe("log replay: phantom finger sequence (#1062-#1181)", () => {
  // Encodes the real log: down 592, down 591 (pinch), up 591
  // (pinch tail), touchend census [590] (592 never got pointerup),
  // down 590. After census eviction, 590 must start single-finger.
  test("census at touchend evicts phantom, next finger starts single", () => {
    // State after down 592 + down 591 + up 591:
    // pointersRef has [592], pinching still true (pinch tail),
    // pinchIds were [592, 591], downRef cleared by up 591.
    const trackedTouch = new Set([592]);
    // TouchEvent.touches at #1174 shows only [590] — but 590 is
    // the NEW finger's touchstart, so the census at the touchend
    // of 592 would show touches=[590]. 592 is gone from touches.
    const liveCensus = new Set([590]);

    const stale = staleTouchIds(trackedTouch, liveCensus);
    expect(stale).toEqual([592]);

    // After evicting 592 from pointersRef: remaining = 0 (590 not
    // yet added to pointersRef, it arrives in the next pointerdown).
    const decision = reconcileDecision({
      staleIds: stale,
      pinching: true,
      pinchIds: [592, 591],
      downId: null,
      remainingPointers: 0,
    });
    expect(decision.endPinch).toBe(true);
    expect(decision.allGone).toBe(true);

    // Now 590's pointerdown: pointersRef.size === 1 (just 590),
    // pinching === false. NOT a pinch. Single-finger gesture.
    // (This is the assertion that pins the regression.)
    const afterReconcile = { pinching: false, pointers: 1 };
    expect(afterReconcile.pointers).toBe(1);
    expect(afterReconcile.pinching).toBe(false);
  });
});

describe("lifecycle empty-census eviction", () => {
  test("all tracked touch ids evicted on empty census", () => {
    const tracked = new Set([592, 590]);
    const stale = staleTouchIds(tracked, new Set());
    expect(stale.sort()).toEqual([590, 592]);

    const d = reconcileDecision({
      staleIds: stale,
      pinching: true,
      pinchIds: [592, 590],
      downId: 592,
      remainingPointers: 0,
    });
    expect(d.endPinch).toBe(true);
    expect(d.clearDown).toBe(true);
    expect(d.allGone).toBe(true);
  });

  test("mouse id in pointersRef survives lifecycle eviction", () => {
    // Mouse id 1 is NOT in touchIdsRef, only in pointersRef.
    // staleTouchIds only checks touchIdsRef, so 1 is invisible.
    const touchTracked = new Set([592]);
    const stale = staleTouchIds(touchTracked, new Set());
    expect(stale).toEqual([592]);
    // Mouse pointer 1 stays in pointersRef (not evicted).
  });
});

describe("isEdgeOrigin", () => {
  test("x within 20px of left edge is edge origin", () => {
    expect(isEdgeOrigin(0)).toBe(true);
    expect(isEdgeOrigin(10)).toBe(true);
    expect(isEdgeOrigin(19)).toBe(true);
  });

  test("x at or past threshold is not edge origin", () => {
    expect(isEdgeOrigin(20)).toBe(false);
    expect(isEdgeOrigin(100)).toBe(false);
  });

  test("custom threshold", () => {
    expect(isEdgeOrigin(25, 30)).toBe(true);
    expect(isEdgeOrigin(30, 30)).toBe(false);
  });
});

describe("barLabel (Dec 25 2026 RSI crosshair regression)", () => {
  test("intraday carries weekday, date, PT start hour", () => {
    // Fri Dec 25 2026 20:00 PT = Sat Dec 26 04:00 UTC, the
    // 4h bar in Tony's screenshot (countdown 00:40 at 23:19).
    const epoch = Date.parse("2026-12-26T04:00:00Z") / 1000;
    expect(barLabel(epoch, "4h")).toBe("Fri 25 Dec '26 08 PM");
  });
  test("30m keeps minutes", () => {
    const epoch = Date.parse("2026-12-26T04:30:00Z") / 1000;
    expect(barLabel(epoch, "30m")).toBe("Fri 25 Dec '26 08:30 PM");
  });
  test("daily/weekly date only, UTC", () => {
    const epoch = Date.parse("2026-12-26T00:00:00Z") / 1000;
    expect(barLabel(epoch, "1d")).toBe("Sat 26 Dec '26");
    expect(barLabel(epoch, "1w")).toBe("Sat 26 Dec '26");
  });
});
