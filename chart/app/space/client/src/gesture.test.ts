// Characterization tests for Epic 5 reuse: these pin the
// results the copied pinch/snap/lock/timing code produced
// before it moved into gesture.ts, including each caller's
// free-snap difference (Ctrl only vs Ctrl+Shift vs magnet).
import { describe, expect, test } from "bun:test";
import {
  CHART_LOCK_OPTIONS,
  clampZoomWidth,
  LONG_PRESS_MS,
  ohlcLevels,
  ohlcLevelsAtY,
  pinchBegin,
  pinchRange,
  resolvePointerUpOwner,
  shiftPinchByAdded,
  snapToLevels,
} from "./gesture";

describe("zoom clamp (5.1)", () => {
  test("4..500 bars", () => {
    expect(clampZoomWidth(1)).toBe(4);
    expect(clampZoomWidth(4)).toBe(4);
    expect(clampZoomWidth(180)).toBe(180);
    expect(clampZoomWidth(500)).toBe(500);
    expect(clampZoomWidth(9999)).toBe(500);
  });
});

describe("pinch (5.1)", () => {
  const range = { from: 100, to: 280 }; // 180 bars
  test("begin captures dist (floored 24), mid, anchor frac", () => {
    const p = pinchBegin({ x: 100, y: 0 }, { x: 200, y: 0 }, range, 190);
    expect(p.dist).toBe(100);
    expect(p.midX).toBe(150);
    expect(p.width).toBe(180);
    expect(p.frac).toBeCloseTo(0.5);
    const close = pinchBegin({ x: 100, y: 0 }, { x: 110, y: 0 }, range, 190);
    expect(close.dist).toBe(24);
  });

  test("spread fingers zoom in 1:1 around anchor", () => {
    const p = pinchBegin({ x: 100, y: 0 }, { x: 200, y: 0 }, range, 190);
    // dist doubles -> width halves, anchor stays centered
    expect(pinchRange(p, 200, 150, 400)).toEqual({ from: 145, to: 235 });
    // dist halves -> width doubles
    expect(pinchRange(p, 50, 150, 400)).toEqual({ from: 10, to: 370 });
  });

  test("midpoint slide pans by pane fraction", () => {
    const p = pinchBegin({ x: 100, y: 0 }, { x: 200, y: 0 }, range, 190);
    // midX +40 on a 400px pane = frac +0.1 at same width
    const r = pinchRange(p, 100, 190, 400);
    expect(r?.from).toBeCloseTo(190 - 0.6 * 180);
    expect(r?.to).toBeCloseTo(190 - 0.6 * 180 + 180);
  });

  test("history prepend mid-pinch keeps the same bars in view", () => {
    // Tony Dec 25 2026: zooming during first load, then the
    // RSI warmup/deep fetch prepends a chunk. The dataset
    // effect shifts the visible range by the added count;
    // the active pinch must shift its anchor with it, or
    // the next move reapplies old logical indexes and jumps
    // roughly one chunk into the past.
    const p = pinchBegin({ x: 100, y: 0 }, { x: 200, y: 0 }, range, 190);
    const before = pinchRange(p, 160, 165, 400);
    const shifted = shiftPinchByAdded(p, 180);
    const after = pinchRange(shifted, 160, 165, 400);
    expect(before).not.toBeNull();
    expect(after).toEqual({
      from: (before?.from ?? 0) + 180,
      to: (before?.to ?? 0) + 180,
    });
    expect(shiftPinchByAdded(p, 0)).toBe(p);
  });

  test("zoom clamps at 4 and 500; too-close fingers no-op", () => {
    const p = pinchBegin({ x: 100, y: 0 }, { x: 200, y: 0 }, range, 190);
    expect(pinchRange(p, 100000, 150, 400)).toEqual({
      from: 188,
      to: 192,
    });
    const wide = pinchRange(p, 24, 150, 400);
    expect((wide?.to ?? 0) - (wide?.from ?? 0)).toBe(500);
    expect(pinchRange(p, 23, 150, 400)).toBeNull();
  });
});

describe("snap (5.2)", () => {
  const candle = { open: 100, high: 110, low: 90, close: 108 };
  test("OHLC+M order and midpoint", () => {
    expect(ohlcLevels(candle)).toEqual([
      ["O", 100],
      ["H", 110],
      ["L", 90],
      ["C", 108],
      ["M", 104],
    ]);
  });

  const levels = ohlcLevelsAtY(candle, (price) => 500 - price * 2);
  // y: O=300 H=280 L=320 C=284 M=292
  test("touch threshold 24px, mouse 14px, strict <", () => {
    expect(snapToLevels(levels, 303, true, false)).toEqual({
      snapPrice: 100,
      snapLabel: "O",
    });
    expect(snapToLevels(levels, 303, false, false).snapPrice).toBe(100);
    // 20px from nearest (M at 292 -> y 312 is 20 from M, 8 from L)
    expect(snapToLevels(levels, 312, true, false).snapLabel).toBe("L");
    // exactly 24px from H (280) and 16 from M: mouse no snap
    expect(snapToLevels(levels, 256, false, false).snapPrice).toBeNull();
    expect(snapToLevels(levels, 256, true, false).snapPrice).toBeNull();
    expect(snapToLevels(levels, 257, true, false).snapLabel).toBe("H");
  });

  test("free rules differ per caller, preserved by the flag", () => {
    // anchorAt / updateCursorAt: Ctrl only frees (Shift does not)
    const ctrlOnly = (ctrl: boolean, _shift: boolean) => ctrl;
    // aimSnapAt / ray drag: Ctrl+Shift frees
    const ctrlShift = (ctrl: boolean, shift: boolean) => ctrl || shift;
    // TP/SL pick: Ctrl+Shift+magnet frees
    const pick = (ctrl: boolean, shift: boolean, magnet: boolean) =>
      ctrl || shift || magnet;
    const y = 301;
    expect(snapToLevels(levels, y, true, ctrlOnly(false, true)).snapPrice).toBe(100);
    expect(snapToLevels(levels, y, true, ctrlOnly(true, false)).snapPrice).toBeNull();
    expect(snapToLevels(levels, y, true, ctrlShift(false, true)).snapPrice).toBeNull();
    expect(snapToLevels(levels, y, true, pick(false, false, true)).snapPrice).toBeNull();
    expect(snapToLevels(levels, y, true, pick(false, false, false)).snapPrice).toBe(100);
  });

  test("off-scale levels never snap; tie keeps earliest", () => {
    const off = ohlcLevelsAtY(candle, () => null);
    expect(snapToLevels(off, 300, true, false).snapPrice).toBeNull();
    const tie = [
      { label: "O", price: 100, y: 290 },
      { label: "C", price: 100, y: 310 },
    ];
    expect(snapToLevels(tie, 300, true, false).snapLabel).toBe("O");
  });
});

describe("lock + timing (5.3)", () => {
  test("one lock shape, one long-press value", () => {
    expect(CHART_LOCK_OPTIONS).toEqual({
      handleScroll: false,
      handleScale: false,
    });
    expect(LONG_PRESS_MS).toBe(450);
  });
});

describe("touch owner priority (5.5)", () => {
  const none = {
    pricePick: false,
    drawAim: false,
    inspectingRelease: false,
    rayDragRelease: false,
    anchorDragRelease: false,
    pinching: false,
  };
  test("generic when nothing owns the touch", () => {
    expect(resolvePointerUpOwner(none)).toBe("generic");
  });
  test("picking beats drawing beats inspecting beats drags beats pinch", () => {
    expect(
      resolvePointerUpOwner({ ...none, pricePick: true, drawAim: true }),
    ).toBe("picking");
    expect(
      resolvePointerUpOwner({ ...none, drawAim: true, inspectingRelease: true }),
    ).toBe("drawing");
    expect(
      resolvePointerUpOwner({
        ...none,
        inspectingRelease: true,
        rayDragRelease: true,
      }),
    ).toBe("inspecting");
    expect(
      resolvePointerUpOwner({
        ...none,
        rayDragRelease: true,
        anchorDragRelease: true,
        pinching: true,
      }),
    ).toBe("ray-drag");
    expect(
      resolvePointerUpOwner({
        ...none,
        anchorDragRelease: true,
        pinching: true,
      }),
    ).toBe("anchor-drag");
    expect(resolvePointerUpOwner({ ...none, pinching: true })).toBe("pinch");
  });
});
