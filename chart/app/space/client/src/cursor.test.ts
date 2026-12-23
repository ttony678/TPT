// Synthetic normal-cursor sequences (Tony Dec 19 2026: normal
// cursor not working well anymore). Covers the decisions that
// broke it: pixel glide origin jumping on refetch, stale-touch
// heal eating pinch re-grabs and long holds, long-press
// placing at a stale point. TP/SL pick sequences stay in
// pick.test.ts, untouched.
import { describe, expect, test } from "bun:test";
import {
  axisLabelCenterY,
  dateLabelTop,
  epochAtBarIdx,
  futureBarTimes,
  futureIdxAtEpoch,
  FUTURE_BARS,
  logicalAtX,
  longPressCanPlace,
  relativeGlideChartPoint,
  shouldHealStaleTouch,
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
