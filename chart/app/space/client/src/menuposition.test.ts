// Drawing popup never blocks an anchor (Tony Dec 26 2026).
import { describe, expect, test } from "bun:test";
import {
  MENU_ANCHOR_CLEARANCE,
  placeMenuAvoidingAnchors,
  type MenuBounds,
  type MenuPoint,
  type MenuSize,
} from "./menuposition";

// Phone-ish pane, trend menu (3 icon buttons + padding).
const bounds: MenuBounds = { left: 0, top: 0, right: 393, bottom: 700 };
const size: MenuSize = { width: 142, height: 54 };

function covers(
  spot: MenuPoint,
  anchors: MenuPoint[],
  clearance = MENU_ANCHOR_CLEARANCE,
): boolean {
  return anchors.some(
    (a) =>
      a.x > spot.x - clearance &&
      a.x < spot.x + size.width + clearance &&
      a.y > spot.y - clearance &&
      a.y < spot.y + size.height + clearance,
  );
}

describe("placeMenuAvoidingAnchors", () => {
  test("already clear: preferred spot unchanged", () => {
    const anchors = [
      { x: 60, y: 600 },
      { x: 330, y: 120 },
    ];
    expect(
      placeMenuAvoidingAnchors({ x: 120, y: 300 }, size, bounds, anchors),
    ).toEqual({ x: 120, y: 300 });
  });

  test("screenshot case: anchor under preferred flips clear", () => {
    // Tap near the lower anchor; preferred menu above the tap
    // would sit on it.
    const anchors = [
      { x: 210, y: 470 },
      { x: 340, y: 180 },
    ];
    const spot = placeMenuAvoidingAnchors(
      { x: 190, y: 440 },
      size,
      bounds,
      anchors,
    );
    expect(covers(spot, anchors)).toBe(false);
  });

  test("both anchors near preferred: clears both", () => {
    const anchors = [
      { x: 150, y: 330 },
      { x: 260, y: 380 },
    ];
    const spot = placeMenuAvoidingAnchors(
      { x: 130, y: 320 },
      size,
      bounds,
      anchors,
    );
    expect(covers(spot, anchors)).toBe(false);
  });

  test("anchors spread across pane: still finds a clear spot", () => {
    const anchors = [
      { x: 40, y: 80 },
      { x: 350, y: 620 },
    ];
    const spot = placeMenuAvoidingAnchors(
      { x: 30, y: 60 },
      size,
      bounds,
      anchors,
    );
    expect(covers(spot, anchors)).toBe(false);
  });

  test("clamps inside pane at right and bottom edges", () => {
    const spot = placeMenuAvoidingAnchors(
      { x: 390, y: 690 },
      size,
      bounds,
      [],
    );
    expect(spot.x + size.width).toBeLessThanOrEqual(bounds.right - 8);
    expect(spot.y + size.height).toBeLessThanOrEqual(bounds.bottom - 8);
    expect(spot.x).toBeGreaterThanOrEqual(bounds.left + 8);
    expect(spot.y).toBeGreaterThanOrEqual(bounds.top + 8);
  });

  test("clamps inside pane at left and top edges", () => {
    const spot = placeMenuAvoidingAnchors({ x: -50, y: -50 }, size, bounds, []);
    expect(spot).toEqual({ x: 8, y: 8 });
  });

  test("edge anchor: menu flips away instead of clamping onto it", () => {
    const anchors = [{ x: 385, y: 350 }];
    const spot = placeMenuAvoidingAnchors(
      { x: 300, y: 330 },
      size,
      bounds,
      anchors,
    );
    expect(covers(spot, anchors)).toBe(false);
    expect(spot.x + size.width).toBeLessThanOrEqual(bounds.right - 8);
  });

  test("single anchor (horizontal drawing) avoided", () => {
    const anchors = [{ x: 200, y: 300 }];
    const spot = placeMenuAvoidingAnchors(
      { x: 180, y: 280 },
      { width: 98, height: 54 },
      bounds,
      anchors,
    );
    expect(
      anchors.some(
        (a) =>
          a.x > spot.x - MENU_ANCHOR_CLEARANCE &&
          a.x < spot.x + 98 + MENU_ANCHOR_CLEARANCE &&
          a.y > spot.y - MENU_ANCHOR_CLEARANCE &&
          a.y < spot.y + 54 + MENU_ANCHOR_CLEARANCE,
      ),
    ).toBe(false);
  });

  test("impossible pane: covers fewest anchors, stays in bounds", () => {
    const tiny: MenuBounds = { left: 0, top: 0, right: 200, bottom: 140 };
    const anchors = [
      { x: 20, y: 20 },
      { x: 180, y: 120 },
    ];
    const spot = placeMenuAvoidingAnchors({ x: 10, y: 10 }, size, tiny, anchors);
    expect(spot.x).toBeGreaterThanOrEqual(8);
    expect(spot.y).toBeGreaterThanOrEqual(8);
    // At most one anchor covered: a spot hugging one corner
    // clears the far anchor.
    const blocked = anchors.filter(
      (a) =>
        a.x > spot.x - MENU_ANCHOR_CLEARANCE &&
        a.x < spot.x + size.width + MENU_ANCHOR_CLEARANCE &&
        a.y > spot.y - MENU_ANCHOR_CLEARANCE &&
        a.y < spot.y + size.height + MENU_ANCHOR_CLEARANCE,
    );
    expect(blocked.length).toBeLessThanOrEqual(1);
  });

  test("stays near preferred when a small shift clears", () => {
    const anchors = [{ x: 200, y: 325 }];
    const spot = placeMenuAvoidingAnchors(
      { x: 150, y: 300 },
      size,
      bounds,
      anchors,
    );
    expect(covers(spot, anchors)).toBe(false);
    expect(Math.hypot(spot.x - 150, spot.y - 300)).toBeLessThan(80);
  });
});
