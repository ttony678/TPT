import { describe, expect, test } from "bun:test";
import { anchorsEqual, snapRayPrice, translateRay } from "./raydrag";

const epochAt = (i: number) => 1700000000 + i * 86400;

describe("translateRay", () => {
  test("horizontal: price only, anchor bar/time unchanged", () => {
    const before = { a: { idx: 10, price: 100, time: epochAt(10) } };
    const out = translateRay("h", before, 5, 1.1, null, epochAt, 100);
    expect(out.a.idx).toBe(10);
    expect(out.a.price).toBeCloseTo(110);
    expect(out.a.time).toBe(epochAt(10));
    expect(out.b).toBeUndefined();
  });

  test("horizontal: snap price wins over ratio", () => {
    const before = { a: { idx: 10, price: 100, time: epochAt(10) } };
    const out = translateRay("h", before, 0, 1.1, 108, epochAt, 100);
    expect(out.a.price).toBe(108);
  });

  test("trend: both anchors translate, shape preserved", () => {
    const before = {
      a: { idx: 10, price: 100, time: epochAt(10) },
      b: { idx: 20, price: 120, time: epochAt(20) },
    };
    const out = translateRay("t", before, 3.4, 0.9, null, epochAt, 100);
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
    const out = translateRay("t", before, 0, 1, 110, epochAt, 100);
    expect(out.a.price).toBe(110);
    expect(out.b?.price).toBeCloseTo(132);
  });

  test("trend: bar shift drags into future slots when allowed", () => {
    const before = {
      a: { idx: 90, price: 100, time: epochAt(90) },
      b: { idx: 98, price: 120, time: epochAt(98) },
    };
    // maxIdx = last future slot (99 loaded + 500 future).
    const out = translateRay("t", before, 10, 1, null, epochAt, 100, 599);
    expect(out.a).toEqual({ idx: 100, price: 100, time: epochAt(100) });
    expect(out.b).toEqual({ idx: 108, price: 120, time: epochAt(108) });
    const far = translateRay("t", before, 9999, 1, null, epochAt, 100, 599);
    expect(far.b?.idx).toBe(599);
  });

  test("trend: bar shift clamps at data edges", () => {
    const before = {
      a: { idx: 90, price: 100, time: epochAt(90) },
      b: { idx: 98, price: 120, time: epochAt(98) },
    };
    const out = translateRay("t", before, 10, 1, null, epochAt, 100);
    expect(out.a.idx).toBe(99);
    expect(out.b?.idx).toBe(99);
    const back = translateRay("t", before, -200, 1, null, epochAt, 100);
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
