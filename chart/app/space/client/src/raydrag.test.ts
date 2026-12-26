import { describe, expect, test } from "bun:test";
import { anchorsEqual, snapRayPrice, translateRay } from "./raydrag";

const epochAt = (i: number) => 1700000000 + i * 86400;

describe("translateRay", () => {
  test("horizontal: price only, anchor bar/time unchanged", () => {
    const before = { a: { idx: 10, price: 100, time: epochAt(10) } };
    const out = translateRay("h", before, 5, 1.1, null, 86400, 100);
    expect(out.a.idx).toBe(10);
    expect(out.a.price).toBeCloseTo(110);
    expect(out.a.time).toBe(epochAt(10));
    expect(out.b).toBeUndefined();
  });

  test("horizontal: snap price wins over ratio", () => {
    const before = { a: { idx: 10, price: 100, time: epochAt(10) } };
    const out = translateRay("h", before, 0, 1.1, 108, 86400, 100);
    expect(out.a.price).toBe(108);
  });

  test("trend: both anchors translate, shape preserved", () => {
    const before = {
      a: { idx: 10, price: 100, time: epochAt(10) },
      b: { idx: 20, price: 120, time: epochAt(20) },
    };
    const out = translateRay("t", before, 3.4, 0.9, null, 86400, 100);
    expect(out.a).toEqual({ idx: 13, price: 90, time: epochAt(13) });
    expect(out.b).toEqual({ idx: 23, price: 108, time: epochAt(23) });
    // b/a ratio (log slope) unchanged
    expect((out.b?.price ?? 0) / out.a.price).toBeCloseTo(1.2);
  });

  test("trend: snap scales both prices, slope survives", () => {
    const before = {
      a: { idx: 10, price: 100, time: epochAt(10) },
      b: { idx: 20, price: 120, time: epochAt(20) },
    };
    const out = translateRay("t", before, 0, 1, 110, 86400, 100);
    expect(out.a.price).toBe(110);
    expect(out.b?.price).toBeCloseTo(132);
  });

  test("trend: bar shift drags into future slots when allowed", () => {
    const before = {
      a: { idx: 90, price: 100, time: epochAt(90) },
      b: { idx: 98, price: 120, time: epochAt(98) },
    };
    // maxIdx = last future slot (99 loaded + 500 future).
    const out = translateRay("t", before, 10, 1, null, 86400, 100, 599);
    expect(out.a).toEqual({ idx: 100, price: 100, time: epochAt(100) });
    expect(out.b).toEqual({ idx: 108, price: 120, time: epochAt(108) });
    const far = translateRay("t", before, 9999, 1, null, 86400, 100, 599);
    expect(far.b?.idx).toBe(599);
  });

  test("trend: bar shift clamps at data edges", () => {
    const before = {
      a: { idx: 90, price: 100, time: epochAt(90) },
      b: { idx: 98, price: 120, time: epochAt(98) },
    };
    const out = translateRay("t", before, 10, 1, null, 86400, 100);
    expect(out.a.idx).toBe(99);
    expect(out.b?.idx).toBe(99);
    const back = translateRay("t", before, -200, 1, null, 86400, 100);
    expect(back.a.idx).toBe(0);
    expect(back.b?.idx).toBe(0);
  });
});

describe("snapRayPrice", () => {
  const levels = [100, 110, 90, 105, 102.5];
  const ys = [200, 100, 300, 150, 175];

  test("nearest level within threshold snaps", () => {
    expect(snapRayPrice(ys, levels, 108, 14)).toBe(110);
    expect(snapRayPrice(ys, levels, 108, 24)).toBe(110);
  });

  test("outside threshold is free", () => {
    expect(snapRayPrice(ys, levels, 130, 14)).toBeNull();
  });

  test("null price y and null level y never snap", () => {
    expect(snapRayPrice(ys, levels, null, 24)).toBeNull();
    expect(snapRayPrice([null, 100], [100, 110], 105, 14)).toBe(110);
  });
});

describe("anchorsEqual", () => {
  test("equal anchors, moved price, missing b", () => {
    const x = { a: { idx: 1, price: 100, time: 5 } };
    expect(anchorsEqual(x, { a: { idx: 1, price: 100, time: 5 } })).toBe(true);
    expect(anchorsEqual(x, { a: { idx: 1, price: 101, time: 5 } })).toBe(false);
    expect(
      anchorsEqual(x, {
        a: { idx: 1, price: 100, time: 5 },
        b: { idx: 2, price: 110, time: 6 },
      }),
    ).toBe(false);
  });
});

describe("translateRay intrabar offset (Dec 26 2026)", () => {
  test("body drag on 4h preserves the :30 offset in stored time", () => {
    // Anchor drawn on 30m at 02:30 inside the 4h bar starting
    // at epochAt(10): fractional idx 10.625 on the 4h view.
    const tf4h = 4 * 3600;
    const t0 = epochAt(10);
    const before = {
      a: { idx: 10.625, price: 100, time: t0 + 9000 },
      b: { idx: 20.625, price: 120, time: t0 + 10 * tf4h + 9000 },
    };
    const out = translateRay("t", before, 2, 1, null, tf4h, 100);
    expect(out.a.idx).toBeCloseTo(12.625, 10);
    expect(out.a.time).toBe(t0 + 9000 + 2 * tf4h);
    expect(out.b?.time).toBe(t0 + 9000 + 12 * tf4h);
    // :30 offset survives: time is never a 4h bar start.
    expect((out.a.time - t0) % tf4h).toBe(9000);
  });
});
