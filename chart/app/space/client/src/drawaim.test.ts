// Synthetic drawing sequences (isolated ownership). Mobile
// (Tony Dec 20 2026, second attempt): cursor seeds center,
// tap+drag moves relative and release leaves it, a still tap
// confirms the anchor at the cursor, trend reseeds for
// anchor 2, pinch tail / cancel never confirm. Desktop
// (Tony Dec 21 2026): hover is the anchor, click places,
// hold+move drags absolute, release confirms, second anchor
// same, no center seed. Device gesture bugs land here as a
// failing
// sequence. The TP/SL pick machine (pick.test.ts) is the
// opposite tap rule (still tap = no-op) and must stay so.
import { describe, expect, test } from "bun:test";
import {
  aimAnchorOf,
  aimNextStage,
  drawDownTransition,
  drawMoveTransition,
  drawUpTransition,
  validDrawPoint,
  type DrawG,
} from "./drawaim";

const idle: DrawG = { k: "idle" };
const down = (
  g: DrawG,
  over: Partial<Parameters<typeof drawDownTransition>[1]> = {},
) =>
  drawDownTransition(g, {
    id: 1,
    touch: true,
    button: 0,
    x: 100,
    y: 200,
    pointers: 1,
    desktop: false,
    ...over,
  });
const move = (
  g: DrawG,
  over: Partial<Parameters<typeof drawMoveTransition>[1]> = {},
) =>
  drawMoveTransition(g, {
    id: 1,
    touch: true,
    x: 100,
    y: 200,
    startPrice: 3000,
    startLogical: 42.5,
    desktop: false,
    ...over,
  });
const up = (
  g: DrawG,
  over: Partial<Parameters<typeof drawUpTransition>[1]> = {},
) =>
  drawUpTransition(g, {
    id: 1,
    type: "pointerup",
    pointersLeft: 0,
    ...over,
  });

describe("still tap confirms the anchor", () => {
  test("quick tap anywhere: pending, release confirms", () => {
    const d = down(idle, { x: 40, y: 600 });
    expect(d.effect).toBe("pending");
    const u = up(d.g);
    expect(u.effect).toBe("confirm");
    expect(u.g).toEqual(idle);
  });

  test("still hold with jitter: moves ignored, release confirms", () => {
    const d = down(idle);
    for (const [x, y] of [
      [103, 198],
      [96, 205],
      [100, 200],
    ]) {
      const m = move(d.g, { x, y });
      expect(m.effect).toBe("ignore");
      expect(m.g).toEqual(d.g);
    }
    expect(up(d.g).effect).toBe("confirm");
  });

  test("cancel before threshold never confirms", () => {
    const d = down(idle);
    expect(up(d.g, { type: "pointercancel" }).effect).toBe("noop");
  });

  test("anchor is the cursor, snapped price when snapped", () => {
    expect(
      aimAnchorOf({
        idx: 42,
        logical: 42.4,
        time: 123,
        price: 3001,
        snapLabel: "H",
        snapPrice: 3010,
      }),
    ).toEqual({ idx: 42, price: 3010, time: 123 });
    expect(
      aimAnchorOf({
        idx: 42,
        logical: 42.4,
        time: 123,
        price: 3001,
        snapLabel: "",
        snapPrice: null,
      }).price,
    ).toBe(3001);
  });
});

describe("tap+drag moves relative, release leaves it", () => {
  test("crossing threshold starts relative drag from raw origin", () => {
    const d = down(idle, { x: 40, y: 600 });
    const m = move(d.g, { x: 40, y: 630 });
    expect(m.effect).toBe("relative");
    expect(m.g).toEqual({
      k: "drag",
      id: 1,
      ox: 40,
      oy: 630,
      startPrice: 3000,
      startLogical: 42.5,
    });
    expect(move(m.g, { x: 30, y: 660 }).effect).toBe("relative");
    // Drag release keeps the cursor, never confirms.
    expect(up(m.g).effect).toBe("keep");
    expect(up(m.g, { type: "pointercancel" }).effect).toBe("keep");
  });

  test("drag, release, then still tap confirms where left", () => {
    const d1 = down(idle);
    const m1 = move(d1.g, { y: 230 });
    expect(up(m1.g).effect).toBe("keep");
    const d2 = down(idle, { x: 300, y: 80 });
    expect(up(d2.g).effect).toBe("confirm");
  });

  test("second drag re-origins from where cursor was left", () => {
    const d1 = down(idle);
    const m1 = move(d1.g, { y: 230 });
    expect(up(m1.g).effect).toBe("keep");
    const d2 = down(idle, { x: 300, y: 80 });
    const m2 = move(d2.g, {
      x: 300,
      y: 110,
      startPrice: 3100,
      startLogical: 44,
    });
    expect(m2.effect).toBe("relative");
    expect(m2.g).toMatchObject({ startPrice: 3100, startLogical: 44 });
  });

  test("non-owner move/up cannot move, confirm, or end the drag", () => {
    const d = down(idle);
    const m = move(d.g, { y: 230 });
    expect(move(m.g, { id: 2, y: 400 }).effect).toBe("ignore");
    expect(up(m.g, { id: 2 }).effect).toBe("ignore");
    expect(up(m.g, { id: 2 }).g).toEqual(m.g);
    const p = down(idle);
    expect(up(p.g, { id: 2 }).effect).toBe("ignore");
  });
});

describe("trend two anchors, horizontal one", () => {
  test("stage flow: h done, t second then done", () => {
    expect(aimNextStage("h", 1)).toBe("done");
    expect(aimNextStage("t", 1)).toBe("second");
    expect(aimNextStage("t", 2)).toBe("done");
  });

  test("full trend: tap, reseed, drag, tap", () => {
    // Anchor 1: still tap confirms.
    expect(up(down(idle).g).effect).toBe("confirm");
    // Anchor 2 reseeds center: drag moves, release keeps,
    // still tap confirms.
    const d = down(idle, { x: 60, y: 500 });
    const m = move(d.g, { x: 60, y: 440 });
    expect(m.effect).toBe("relative");
    expect(up(m.g).effect).toBe("keep");
    expect(up(down(idle, { x: 200, y: 300 }).g).effect).toBe("confirm");
  });
});

describe("pinch zooms, tail never confirms", () => {
  test("second finger pinches; tail release is not a tap", () => {
    const d = down(idle);
    const p = down(d.g, { id: 2, pointers: 2 });
    expect(p.effect).toBe("pinch");
    expect(move(p.g, { id: 2, y: 260 }).effect).toBe("pinch");
    const tail = up(p.g, { id: 2, pointersLeft: 1 });
    expect(tail.effect).toBe("pinch-tail");
    expect(tail.g).toEqual({ k: "pinch" });
    expect(move(tail.g, { id: 1, y: 300 }).effect).toBe("pinch");
    // Last finger lifting after pinch must not confirm.
    expect(up(tail.g, { id: 1, pointersLeft: 0 }).effect).toBe("pinch-end");
    // Next touch after pinch is a fresh pending (tap confirms).
    expect(down(idle).effect).toBe("pending");
  });

  test("pinch mid-drag keeps cursor and ends idle", () => {
    const d = down(idle);
    const m = move(d.g, { y: 240 });
    const p = down(m.g, { id: 2, pointers: 2 });
    expect(p.g).toEqual({ k: "pinch" });
    expect(up(p.g, { pointersLeft: 0 }).effect).toBe("pinch-end");
  });
});

describe("mobile mouse keeps center-seeded paradigm", () => {
  test("hover ignored; click confirms; click+drag relative", () => {
    expect(move(idle, { touch: false }).effect).toBe("ignore");
    const d = down(idle, { touch: false });
    expect(d.effect).toBe("pending");
    expect(up(d.g).effect).toBe("confirm");
    const d2 = down(idle, { touch: false });
    const m = move(d2.g, { touch: false, y: 260 });
    expect(m.effect).toBe("relative");
    expect(up(m.g).effect).toBe("keep");
    expect(down(idle, { touch: false, button: 2 }).effect).toBe("ignore");
  });
});

describe("desktop cursor is the anchor", () => {
  const desk = { touch: false, desktop: true };
  test("hover absolute; click places; release confirms", () => {
    expect(move(idle, desk).effect).toBe("absolute");
    const d = down(idle, desk);
    expect(d.effect).toBe("place");
    expect(d.g).toEqual({ k: "desktop", id: 1 });
    expect(up(d.g).effect).toBe("confirm");
    expect(up(d.g).g).toEqual(idle);
  });

  test("click+hold+move drags absolute, no threshold, release confirms", () => {
    const d = down(idle, desk);
    // Even 1px held movement follows the pointer absolute.
    expect(move(d.g, { ...desk, x: 101, y: 201 }).effect).toBe("absolute");
    expect(move(d.g, { ...desk, x: 400, y: 600 }).effect).toBe("absolute");
    expect(up(d.g).effect).toBe("confirm");
  });

  test("second anchor repeats hover/place/hold-move/confirm", () => {
    expect(up(down(idle, desk).g).effect).toBe("confirm");
    expect(move(idle, desk).effect).toBe("absolute");
    const d2 = down(idle, desk);
    expect(move(d2.g, { ...desk, y: 260 }).effect).toBe("absolute");
    expect(up(d2.g).effect).toBe("confirm");
  });

  test("cancel never confirms; non-owner and right button ignored", () => {
    const d = down(idle, desk);
    expect(up(d.g, { type: "pointercancel" }).effect).toBe("noop");
    expect(move(d.g, { ...desk, id: 2 }).effect).toBe("ignore");
    expect(up(d.g, { id: 2 }).effect).toBe("ignore");
    expect(down(idle, { ...desk, button: 2 }).effect).toBe("ignore");
  });
});

describe("point filter", () => {
  test("only finite non-zero points move; no teleport lockout", () => {
    expect(validDrawPoint(0, 0)).toBe(false);
    expect(validDrawPoint(NaN, 10)).toBe(false);
    expect(validDrawPoint(10, Infinity)).toBe(false);
    expect(validDrawPoint(500, 500)).toBe(true);
    const d = down(idle);
    const m = move(d.g, { y: 230 });
    expect(move(m.g, { x: 0, y: 0 }).effect).toBe("ignore");
    expect(move(m.g, { x: 400, y: 600 }).effect).toBe("relative");
  });
});
