import { describe, expect, test } from "bun:test";
import {
  appendDebugLine,
  debugGestureKind,
  fmtDebugClock,
  fmtDebugGestureSummary,
  fmtDebugNum,
  fmtDebugPointList,
  fmtDebugXY,
  moveDebugGesture,
  resolveDebugLogEnabled,
  shouldLogThrottled,
  startDebugGesture,
} from "./debuglog";

describe("appendDebugLine", () => {
  test("appends under the cap", () => {
    expect(appendDebugLine(["a"], "b", 3)).toEqual(["a", "b"]);
  });
  test("drops oldest past the cap", () => {
    expect(appendDebugLine(["a", "b", "c"], "d", 3)).toEqual(["b", "c", "d"]);
  });
});

describe("resolveDebugLogEnabled (config flag)", () => {
  test("flag off, no query: hidden", () => {
    expect(resolveDebugLogEnabled(false, "")).toBe(false);
    expect(resolveDebugLogEnabled(false, "?symbol=ETHUSDT")).toBe(false);
    expect(resolveDebugLogEnabled(false, "?debug=0")).toBe(false);
  });
  test("flag on: enabled regardless of query", () => {
    expect(resolveDebugLogEnabled(true, "")).toBe(true);
    expect(resolveDebugLogEnabled(true, "?debug=0")).toBe(true);
  });
  test("one-off URL override enables for that load", () => {
    expect(resolveDebugLogEnabled(false, "?debug=1")).toBe(true);
    expect(resolveDebugLogEnabled(false, "?pickdebug=1")).toBe(true);
  });
});

describe("shouldLogThrottled", () => {
  test("first sample always logs", () => {
    expect(shouldLogThrottled(undefined, 1000)).toBe(true);
  });
  test("samples inside the interval are suppressed", () => {
    expect(shouldLogThrottled(1000, 1050)).toBe(false);
    expect(shouldLogThrottled(1000, 1119)).toBe(false);
  });
  test("sample at/after the interval logs", () => {
    expect(shouldLogThrottled(1000, 1120)).toBe(true);
    expect(shouldLogThrottled(1000, 2000)).toBe(true);
  });
});

describe("formatting", () => {
  test("numbers stay compact, missing reads as dash", () => {
    expect(fmtDebugNum(42)).toBe("42");
    expect(fmtDebugNum(1234.56789, 2)).toBe("1234.57");
    expect(fmtDebugNum(null)).toBe("-");
    expect(fmtDebugNum(Number.NaN)).toBe("-");
    expect(fmtDebugXY(10.4, 20.6)).toBe("10,21");
    expect(fmtDebugXY(null, 5)).toBe("-,5");
  });
  test("clock carries milliseconds", () => {
    const d = new Date(2026, 11, 19, 14, 5, 6, 7);
    expect(fmtDebugClock(d)).toBe("14:05:06.007");
  });
  test("point list shows every finger location", () => {
    expect(fmtDebugPointList([])).toBe("-");
    expect(
      fmtDebugPointList([
        { id: 1, x: 120.4, y: 340.6 },
        { id: 2, x: 200, y: 300 },
      ]),
    ).toBe("1@120,341+2@200,300");
  });
});

describe("gesture summary (tap duration / dragging / locations)", () => {
  test("still tap: duration, no travel", () => {
    const g = startDebugGesture(3, "touch", 120, 340, 1000);
    expect(fmtDebugGestureSummary(g, 121, 341, 1120)).toBe(
      "id=3 touch held=120ms kind=tap moves=0 from=120,340 to=121,341 travel=1px path=1px maxd=1px",
    );
  });
  test("hold past the long-press threshold reads hold", () => {
    const g = startDebugGesture(3, "touch", 120, 340, 1000);
    const s = fmtDebugGestureSummary(g, 120, 340, 1600);
    expect(s).toContain("held=600ms");
    expect(s).toContain("kind=hold");
  });
  test("drag accumulates moves, path, and max excursion", () => {
    let g = startDebugGesture(4, "touch", 100, 100, 0);
    g = moveDebugGesture(g, 130, 100, 50);
    g = moveDebugGesture(g, 130, 140, 100);
    // Release back near the start: travel small, path/maxd keep
    // the excursion so a drag that returned still reads drag.
    const s = fmtDebugGestureSummary(g, 105, 105, 200);
    expect(s).toContain("held=200ms");
    expect(s).toContain("kind=drag");
    expect(s).toContain("moves=2");
    expect(s).toContain("from=100,100");
    expect(s).toContain("to=105,105");
    expect(s).toContain("maxd=50px");
  });
  test("kind thresholds match the app (10px drag, 450ms hold)", () => {
    expect(debugGestureKind(100, 10)).toBe("tap");
    expect(debugGestureKind(100, 11)).toBe("drag");
    expect(debugGestureKind(449, 0)).toBe("tap");
    expect(debugGestureKind(450, 0)).toBe("hold");
    expect(debugGestureKind(600, 40)).toBe("hold-drag");
  });
});
