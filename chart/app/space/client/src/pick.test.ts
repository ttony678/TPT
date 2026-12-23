// Synthetic TP/SL pick sequences, centered-cursor paradigm
// (Tony Dec 19 2026): cursor always up (centered blank, or
// seeded at existing price), still tap/hold is a no-op (never
// places, never clears), tap+move drags relative and only
// movement writes the textbox, pinch tail, cancel, mouse same.
// Device gesture bugs should land here as a failing sequence.
import { describe, expect, test } from "bun:test";
import {
  pickDownTransition,
  pickMoveTransition,
  pickUpTransition,
  snapLevel,
  tpSlPickLabel,
  validPickPoint,
  type PickG,
} from "./pick";

const idle: PickG = { k: "idle" };
const down = (
  g: PickG,
  over: Partial<Parameters<typeof pickDownTransition>[1]> = {},
) =>
  pickDownTransition(g, {
    id: 1,
    touch: true,
    button: 0,
    x: 100,
    y: 200,
    pointers: 1,
    ...over,
  });
const move = (
  g: PickG,
  over: Partial<Parameters<typeof pickMoveTransition>[1]> = {},
) =>
  pickMoveTransition(g, {
    id: 1,
    touch: true,
    x: 100,
    y: 200,
    startPrice: 3000,
    startLogical: 42.5,
    ...over,
  });
const up = (
  g: PickG,
  over: Partial<Parameters<typeof pickUpTransition>[1]> = {},
) =>
  pickUpTransition(g, {
    id: 1,
    type: "pointerup",
    pointersLeft: 0,
    ...over,
  });

describe("still tap / hold is a no-op", () => {
  test("quick tap away from cursor: pending, release noop", () => {
    const d = down(idle, { x: 40, y: 600 });
    expect(d.effect).toBe("pending");
    expect(up(d.g).effect).toBe("noop");
    expect(up(d.g).g).toEqual(idle);
  });

  test("still hold: jitter under threshold ignored, release noop", () => {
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
    expect(up(d.g).effect).toBe("noop");
  });

  test("repeated taps never clear: each is pending -> noop", () => {
    for (let i = 0; i < 3; i++) {
      const d = down(idle, { x: 50 + i * 80, y: 120 + i * 90 });
      expect(d.effect).toBe("pending");
      expect(up(d.g).effect).toBe("noop");
    }
  });

  test("cancel before threshold is noop too", () => {
    const d = down(idle);
    expect(up(d.g, { type: "pointercancel" }).effect).toBe("noop");
  });
});

describe("tap+move drags relative, movement writes", () => {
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
    // Later moves stay relative; release never applies coords.
    expect(move(m.g, { x: 30, y: 660 }).effect).toBe("relative");
    expect(up(m.g).effect).toBe("keep");
    expect(up(m.g, { type: "pointercancel" }).effect).toBe("keep");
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

  test("non-owner move/up cannot move or end the drag", () => {
    const d = down(idle);
    const m = move(d.g, { y: 230 });
    expect(move(m.g, { id: 2, y: 400 }).effect).toBe("ignore");
    expect(up(m.g, { id: 2 }).effect).toBe("ignore");
    expect(up(m.g, { id: 2 }).g).toEqual(m.g);
  });
});

describe("pinch", () => {
  test("second finger pinches; tail never taps or drags", () => {
    const d = down(idle);
    const p = down(d.g, { id: 2, pointers: 2 });
    expect(p.effect).toBe("pinch");
    expect(move(p.g, { id: 2, y: 260 }).effect).toBe("pinch");
    const tail = up(p.g, { id: 2, pointersLeft: 1 });
    expect(tail.effect).toBe("pinch-tail");
    expect(tail.g).toEqual({ k: "pinch" });
    // Remaining finger moving is pinch, not a relative drag.
    expect(move(tail.g, { id: 1, y: 300 }).effect).toBe("pinch");
    const p2 = down(tail.g, { id: 2, pointers: 2 });
    expect(p2.effect).toBe("pinch");
    expect(up(p2.g, { id: 2, pointersLeft: 1 }).effect).toBe("pinch-tail");
    const end = up(p2.g, { id: 1, pointersLeft: 0 });
    expect(end.effect).toBe("pinch-end");
    // Next touch after pinch is a fresh pending (tap = noop).
    expect(down(end.g).effect).toBe("pending");
  });

  test("pinch mid-drag keeps cursor and ends idle", () => {
    const d = down(idle);
    const m = move(d.g, { y: 240 });
    const p = down(m.g, { id: 2, pointers: 2 });
    expect(p.g).toEqual({ k: "pinch" });
    expect(up(p.g, { pointersLeft: 0 }).effect).toBe("pinch-end");
  });
});

describe("mouse same paradigm", () => {
  test("hover ignored; click noop; click+drag relative", () => {
    expect(move(idle, { touch: false }).effect).toBe("ignore");
    const d = down(idle, { touch: false });
    expect(d.effect).toBe("pending");
    expect(up(d.g).effect).toBe("noop");
    const d2 = down(idle, { touch: false });
    const m = move(d2.g, { touch: false, y: 260 });
    expect(m.effect).toBe("relative");
    expect(move(m.g, { touch: false, id: 9, y: 260 }).effect).toBe("ignore");
    expect(up(m.g).effect).toBe("keep");
    expect(down(idle, { touch: false, button: 2 }).effect).toBe("ignore");
  });
});

describe("point filter + snap", () => {
  test("only finite non-zero points move; no teleport lockout", () => {
    expect(validPickPoint(0, 0)).toBe(false);
    expect(validPickPoint(NaN, 10)).toBe(false);
    expect(validPickPoint(10, Infinity)).toBe(false);
    expect(validPickPoint(500, 500)).toBe(true);
    const d = down(idle);
    const m = move(d.g, { y: 230 });
    expect(move(m.g, { x: 0, y: 0 }).effect).toBe("ignore");
    // A far jump after a rejected point still moves.
    expect(move(m.g, { x: 400, y: 600 }).effect).toBe("relative");
  });

  test("snap nearest level within threshold; free never snaps", () => {
    const levels = [
      { label: "O", price: 100, y: 200 },
      { label: "H", price: 110, y: 170 },
      { label: "M", price: 105, y: 185 },
    ];
    expect(snapLevel(levels, 190, 24, false)).toEqual({
      snapPrice: 105,
      snapLabel: "M",
    });
    expect(snapLevel(levels, 230, 24, false).snapPrice).toBeNull();
    expect(snapLevel(levels, 185, 24, true).snapPrice).toBeNull();
  });
});

describe("TP/SL left label percent (Tony Dec 21 2026)", () => {
  test("TP/SL + percent from entry, snap letter when snapped", () => {
    // Long: TP above entry +, SL below entry -.
    expect(tpSlPickLabel("tp", 102.906, 100, "long", "H", true)).toBe(
      "TP +2.9% H",
    );
    expect(tpSlPickLabel("sl", 98.76, 100, "long", "", true)).toBe(
      "SL -1.2%",
    );
    // Short flips: TP below entry +, SL above entry -.
    expect(tpSlPickLabel("tp", 97.1, 100, "short", "M", true)).toBe(
      "TP +2.9% M",
    );
    expect(tpSlPickLabel("sl", 101.24, 100, "short", "O", true)).toBe(
      "SL -1.2% O",
    );
    // Every snap letter rides along; junk never paints.
    for (const letter of ["O", "H", "L", "C", "M"])
      expect(tpSlPickLabel("tp", 110, 100, "long", letter, true)).toBe(
        `TP +10% ${letter}`,
      );
    expect(tpSlPickLabel("tp", 110, 100, "long", "X", true)).toBe("TP +10%");
  });

  test("one decimal max, zero unsigned", () => {
    expect(tpSlPickLabel("tp", 103, 100, "long", "", true)).toBe("TP +3%");
    expect(tpSlPickLabel("tp", 103.04, 100, "long", "", true)).toBe("TP +3%");
    expect(tpSlPickLabel("tp", 103.06, 100, "long", "", true)).toBe(
      "TP +3.1%",
    );
    expect(tpSlPickLabel("sl", 100, 100, "long", "", true)).toBe("SL 0%");
    expect(tpSlPickLabel("sl", 99.96, 100, "long", "", true)).toBe("SL 0%");
  });

  test("unchosen centered cursor and missing entry invent nothing", () => {
    expect(tpSlPickLabel("tp", 110, 100, "long", "", false)).toBe("TP");
    expect(tpSlPickLabel("sl", 90, null, "long", "L", true)).toBe("SL L");
    expect(tpSlPickLabel("tp", 110, 0, "long", "", true)).toBe("TP");
    // Direction unpicked: raw signed move from entry.
    expect(tpSlPickLabel("tp", 110, 100, "", "", true)).toBe("TP +10%");
  });
});
