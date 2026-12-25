// What the real client paints for fixed bars: App.tsx paint() run on
// a recording canvas. Replaces the render() source checks for
// drawing, setups, labels, and pane clipping. No browser, no network.
//
// Run: bun test chart/tests
import { describe, expect, test } from "bun:test";
import { computeMidDots } from "../app/space/client/src/perf";
import { DEFAULT_TOGGLES } from "../app/space/client/src/prefs";
import {
  AXIS_W, FIXTURE, HEIGHT, PANE_H, PANE_W, WIDTH, paint, store, xOf, yOf,
} from "./app_harness";

type Any = any;
const DAY = 86400;
const START = Date.UTC(2026, 11, 1) / 1000; // bar 19 = Dec 20 2026
const epoch = (i: number) => START + i * DAY;
const iso = (i: number) => new Date(epoch(i) * 1000).toISOString().slice(0, 10);

// Bar 0 has a big body (110 -> 130); the rest drift up above its
// midpoint, so every midpoint stays defended.
const bars = Array.from({ length: 20 }, (_, i) => {
  const open = i === 0 ? 110 : 122 + 0.3 * i;
  const close = i === 0 ? 130 : open + 2;
  return { time: iso(i), open, high: close + 1, low: open - 1, close };
});
const last = bars[19]!;
const CLIP = [0, 0, PANE_W, PANE_H];
const on = (over: Any) => ({ ...DEFAULT_TOGGLES, ...over });
const near = (got: number[][] | undefined, want: number[][]) => {
  expect(got).toHaveLength(want.length);
  want.forEach((p, i) => p.forEach((v, j) => expect(got![i]![j]!).toBeCloseTo(v, 6)));
};
const dots = (ops: Any[], r: number) =>
  ops.filter((o) => o.op === "fill" && o.path.length === 1 && o.path[0][2] === r && o.path[0][4] === 7);
const stroke = (r: Any, style: string, width?: number) =>
  r.strokes.filter((s: Any) => s.style === style && (width === undefined || s.width === width));

const h = (id: number, idx: number, price: number) =>
  ({ id, type: "h", a: { idx, price, time: epoch(idx) } });
const t = (id: number, a: [number, number], b: [number, number]) => ({
  id, type: "t",
  a: { idx: a[0], price: a[1], time: epoch(a[0]) },
  b: { idx: b[0], price: b[1], time: epoch(b[0]) },
});
const nowSec = () => Math.floor(Date.now() / 1000);
const setup = (over: Any = {}) => ({
  id: 1, drawingId: 5, symbol: "ETHUSDT", direction: "long", status: "watching",
  trigger: "close", tf: "4h", lineTf: "1d", tp: null, sl: null,
  entryPrice: null, entryTime: null, exitDrawingId: null, exitPrice: null,
  instrument: "spot", size: 0.5, margin: null, leverage: null,
  category: "reps", maxWait: "1 month", createdAt: nowSec(), ...over,
});

describe("midpoint dots", () => {
  test("arithmetic midpoint through the log scale, never the pixel middle", () => {
    const S = store(bars, { midDots: computeMidDots(bars) });
    const got = dots(paint(S).ops, 2.5);
    expect(got).toHaveLength(20); // 19 defended closed bars + the live bar
    expect(got[0].path[0][0]).toBe(xOf(0));
    expect(got[0].path[0][1]).toBeCloseTo(yOf(120), 6);
    expect(Math.abs(got[0].path[0][1] - (yOf(110) + yOf(130)) / 2)).toBeGreaterThan(3);
    expect(got[0].style).toBe("#00e676");
    expect(got[19].path[0][1]).toBeCloseTo(yOf((last.open + last.close) / 2), 6);
  });

  test("bodies under 6px and the midpoints toggle paint none", () => {
    const flat = bars.map((b) => ({ ...b, open: 120, close: 120.1 }));
    expect(dots(paint(store(flat, { midDots: computeMidDots(flat) })).ops, 2.5)).toHaveLength(0);
    const off = store(bars, { midDots: computeMidDots(bars), toggles: on({ midpoints: false }) });
    expect(dots(paint(off).ops, 2.5)).toHaveLength(0);
  });

  test("Dec 4 fixture bar: 1514.425, the value the page was checked on", () => {
    const bar = FIXTURE["1d"].data.find((r: Any) => r.time === "2026-12-04");
    // One closed bar plus a live bar: nothing can undefend it.
    const got = computeMidDots([bar, bar]);
    expect(got).toHaveLength(1);
    expect(got[0]!.mid).toBeCloseTo(1514.425, 2);
  });
});

describe("computed indicators", () => {
  const fvg = [
    { start: iso(2), end: iso(19), lo: 118, hi: 121, bull: true, mitigated: false },
    { start: iso(3), end: iso(8), lo: 118, hi: 121, bull: true, mitigated: true },
  ];
  const withFvg = (over: Any = {}) => {
    const S = store(bars, { fvgIdx: [{ start: 2, end: 19 }, { start: 3, end: 8 }], ...over });
    S.dataset.fvg = fvg;
    return S;
  };

  test("unmitigated FVG reaches the axis, mitigated keeps its end", () => {
    const boxes = paint(withFvg()).fvgOps.filter((o) => o.clip);
    expect(boxes.map((b) => b.style)).toEqual(["rgba(8,153,129,0.45)", "rgba(165,214,167,0.15)"]);
    expect(boxes[0]!.rect![0]).toBe(xOf(2));
    expect(boxes[0]!.rect![0]! + boxes[0]!.rect![2]!).toBe(PANE_W);
    expect(boxes[1]!.rect![0]! + boxes[1]!.rect![2]!).toBe(xOf(8) + 10);
    for (const b of boxes) expect(b.clip).toEqual(CLIP);
  });

  test("FVG sub-toggles hide their own boxes", () => {
    const styles = (over: Any) =>
      paint(withFvg({ toggles: on(over) })).fvgOps.filter((o) => o.clip).map((o) => o.style);
    expect(styles({ fvg: false })).toEqual(["rgba(165,214,167,0.15)"]);
    expect(styles({ fvgInvalidated: false })).toEqual(["rgba(8,153,129,0.45)"]);
  });

  test("defended opens tick at the resolved bar, unresolved ones skip", () => {
    const S = store(bars, { openIdx: [7, -1] });
    S.dataset.opens = [
      { start: iso(7), idx: 999, price: 124, bull: true }, // stale idx is ignored
      { start: "2020-01-01", idx: 1, price: 124, bull: true },
    ];
    const ticks = paint(S).strokes.filter((s) => s.width === 4);
    expect(ticks).toHaveLength(1);
    near(ticks[0]!.path, [[xOf(7) - 3.95, yOf(124)], [xOf(7) + 3.95, yOf(124)]]);
  });

  test("trends: off by default, 1d blue to the axis, invalidated stops dashed", () => {
    const slope = -0.001;
    const line = {
      x1: iso(0), y1: 131, x2: iso(19), y2: 131 * Math.exp(slope * 19),
      slope, kind: "high", broken: false, invalidated: false,
    };
    const make = (toggles: Any, over: Any = {}) => {
      const S = store(bars, { trendIdx: [{ x1: 0, x2: 19 }], toggles: on(toggles) });
      S.dataset.lines = [{ ...line, ...over }];
      return paint(S);
    };
    expect(stroke(make({}), "rgba(33,150,243,0.9)")).toHaveLength(0);
    const [active] = stroke(make({ activeTrends: true }), "rgba(33,150,243,0.9)");
    const beyond = (PANE_W - xOf(19)) / 10;
    near(active.path, [
      [xOf(0), yOf(131)],
      [PANE_W, yOf(line.y2 * Math.exp(slope * beyond))],
    ]);
    const [dead] = stroke(
      make({ invalidatedTrends: true }, { invalidated: true }), "rgba(33,150,243,0.35)");
    expect(dead.dash).toEqual([6, 5]);
    expect(dead.path[1][0]).toBe(xOf(19));
  });

  test("trend stroke color comes from the dataset, invalidated fades it", () => {
    // Epic 8.4: replaces the ds.color source-text pin. A color no
    // timeframe uses, so hardcoding the 1d blue would fail here.
    const line = {
      x1: iso(0), y1: 131, x2: iso(19), y2: 128,
      slope: -0.001, kind: "high", broken: false, invalidated: false,
    };
    const make = (over: Any = {}) => {
      const S = store(bars, {
        trendIdx: [{ x1: 0, x2: 19 }],
        toggles: on({ activeTrends: true, invalidatedTrends: true }),
      });
      S.dataset.color = "rgba(1,2,3,0.9)";
      S.dataset.lines = [{ ...line, ...over }];
      return paint(S);
    };
    expect(stroke(make(), "rgba(1,2,3,0.9)")).toHaveLength(1);
    expect(stroke(make({ invalidated: true }), "rgba(1,2,3,0.35)")).toHaveLength(1);
  });
});

describe("hand drawings", () => {
  test("white rays start at the anchor and reach the axis on the log slope", () => {
    const r = paint(store(bars, { drawings: [h(1, 4, 125), t(2, [2, 120], [12, 126])] }));
    const [flat, trend] = stroke(r, "#ffffff", 1.5);
    near(flat.path, [[xOf(4), yOf(125)], [PANE_W, yOf(125)]]);
    const slope = Math.log(126 / 120) / 10;
    const at = 126 * Math.exp((slope * (PANE_W - xOf(12))) / 10);
    near(trend.path, [[xOf(2), yOf(120)], [PANE_W, yOf(at)]]);
  });

  test("horizontal ray label is a hidden-line library label, white on black text", () => {
    const { priceLines } = paint(store(bars, { drawings: [h(1, 4, 115), t(2, [2, 120], [12, 126])] }));
    expect(priceLines).toHaveLength(1); // a trend has no constant price
    expect(priceLines[0]).toMatchObject({
      price: 115, lineVisible: false, axisLabelColor: "#ffffff", axisLabelTextColor: "#000000",
    });
  });

  test("selection lights one instance, even with a duplicate id", () => {
    const S = store(bars, {
      drawings: [t(7, [2, 120], [12, 126]), h(7, 4, 125)], selectedId: 7, selectedIdx: 0,
    });
    const got = dots(paint(S).ops, 3);
    expect(got.map((d) => [d.path[0][0], d.style])).toEqual([
      [xOf(2), "#2962ff"], [xOf(12), "#2962ff"],
    ]);
  });

  test("aiming: blue dot and preview from the cursor to the axis", () => {
    const S = store(bars, {
      drawAim: {
        kind: "h", stage: 1, first: null,
        cursor: { idx: 10, logical: 10, time: epoch(10), price: 124.9, snapLabel: "H", snapPrice: 125 },
      },
    });
    const r = paint(S);
    const [dot] = dots(r.ops, 3);
    expect(dot.style).toBe("#2962ff");
    near([dot.path[0].slice(0, 2)], [[xOf(10), yOf(125)]]);
    near(stroke(r, "rgba(41,98,255,0.6)", 2)[0].path, [[xOf(10), yOf(125)], [PANE_W, yOf(125)]]);
    expect(r.texts).toContain("H 125.00");
  });
});

describe("chart-local setups", () => {
  const drawings = [h(5, 4, 125)];
  const run = (su: Any, over: Any = {}) => paint(store(bars, { drawings, setups: [su], ...over }));

  test("waiting: thin white ray, direction pill left of the anchor, short dots", () => {
    const r = run(setup({ tp: 135, sl: 115 }));
    // Hand ray and waiting ray: same thin white stroke, nothing thicker.
    expect(stroke(r, "#ffffff").map((s: Any) => s.width)).toEqual([1.5, 1.5]);
    expect(r.texts.find((x) => x.startsWith("Wait C+ 4h · exp "))).toBeDefined();
    const pill = r.ops.find((o) => o.op === "fill" && o.path![0]![3] === 18)!;
    expect(pill.style).toBe("#00e676");
    expect(pill.path![0]![0]!).toBeGreaterThanOrEqual(4);
    expect(stroke(r, "#00e676", 1.5)[0].dash).toEqual([2, 4]);
    expect(stroke(r, "#ff5252", 1.5)[0].dash).toEqual([2, 4]);
    expect(r.texts.join(" ")).not.toMatch(/WATCHING|LIVE|ENTRY|long|short|qty/);
  });

  test("short waits C- in red; expired goes gray with no waiting stroke", () => {
    const short = run(setup({ direction: "short" }));
    expect(short.texts.some((x) => x.startsWith("Wait C- 4h"))).toBe(true);
    expect(short.ops.some((o) => o.op === "fill" && o.style === "#ff5252")).toBe(true);
    const old = run(setup({ createdAt: nowSec() - 90 * DAY }));
    expect(old.texts.some((x) => x.startsWith("Expired C+ 4h"))).toBe(true);
    expect(old.ops.some((o) => o.op === "fill" && o.style === "#b0bec5")).toBe(true);
    expect(stroke(old, "#ffffff")).toHaveLength(1); // only the hand ray
  });

  test("limit entry shows its 0.3% buffer twin", () => {
    const [twin] = stroke(run(setup({ trigger: "line_limit" })), "rgba(255,255,255,0.55)", 1);
    expect(twin.dash).toEqual([2, 4]);
    expect(twin.path[0][1]).toBeCloseTo(yOf(125 * 1.003), 6);
  });

  const liveSetup = (over: Any = {}) => setup({
    status: "live", entryPrice: 122, entryTime: epoch(10) + DAY / 2,
    tp: 135, sl: 115, exitPrice: 118, ...over,
  });

  test("live: entry, TP, SL and price exit all start at the fill", () => {
    const r = run(liveSetup());
    const [entry] = stroke(r, "#00e676", 2);
    near(entry.path, [[xOf(10) + 5, yOf(122)], [PANE_W, yOf(122)]]); // mid-bar fill
    const [tp] = stroke(r, "#00e676", 1.5);
    const [sl] = stroke(r, "#ff5252", 1.5);
    const [exit] = stroke(r, "#7d8797", 2.5);
    for (const line of [tp, sl, exit]) expect(line.path[0][0]).toBe(xOf(10) + 5);
    expect([tp.dash, sl.dash, exit.dash]).toEqual([[9, 6], [9, 6], []]);
    expect(r.texts).toContain("Exit C- 118");
    expect(r.texts.join(" ")).not.toMatch(/Wait|LIVE|ENTRY/);
    // The line that put us in is muted.
    expect(stroke(r, "rgba(209,212,220,0.65)", 1.5)).toHaveLength(1);
  });

  test("live with no fill time starts at the drawing's anchor", () => {
    const [entry] = stroke(run(liveSetup({ entryTime: null })), "#00e676", 2);
    expect(entry.path[0][0]).toBe(xOf(4));
  });

  test("axis labels: entry blue, TP green, SL bearish red with black text", () => {
    const by = Object.fromEntries(run(liveSetup()).priceLines.map((l) => [l.price, l]));
    expect([by[122].axisLabelColor, by[122].axisLabelTextColor]).toEqual(["#2962ff", "#ffffff"]);
    expect([by[135].axisLabelColor, by[135].axisLabelTextColor]).toEqual(["#00e676", "#05070a"]);
    expect([by[115].axisLabelColor, by[115].axisLabelTextColor]).toEqual(["#ef5350", "#05070a"]);
  });

  test("exit ray badge says which side closes it", () => {
    const two = { drawings: [h(5, 4, 125), h(6, 8, 118)] };
    const r = run(setup({ exitDrawingId: 6 }), two);
    expect(r.texts).toContain("Exit C-");
    expect(stroke(r, "#7d8797", 2.5)).toHaveLength(1);
    expect(run(setup({ exitDrawingId: 6, direction: "short" }), two).texts).toContain("Exit C+");
  });

  test("quantity and P&L only behind their toggle; Positions hides live", () => {
    expect(run(liveSetup()).texts.join(" ")).not.toMatch(/qty|%/);
    const shown = run(liveSetup(), { toggles: on({ pnlQty: true }) }).texts.join(" ");
    expect(shown).toContain("qty 0.5");
    expect(shown).toMatch(/\+\d+\.\d\d%/);
    const hidden = run(liveSetup(), { toggles: on({ positions: false }) });
    expect(stroke(hidden, "#00e676")).toHaveLength(0);
    expect(hidden.texts).not.toContain("Exit C- 118");
  });
});

describe("imported TPT setups", () => {
  const overlay = (over: Any = {}) => ({
    state: "watching", status: "watching", direction: "long", timeframe: "1d",
    entryKind: "close", entryPrice: null, entryTime: null,
    entryLine: { a: { time: epoch(4), price: 125 }, b: { time: epoch(12), price: 125 } },
    lineLimitBufferPct: null, tp: 135, sl: null, exitPrice: null,
    exitLine: { a: { time: epoch(2), price: 119 }, b: { time: epoch(12), price: 119 } },
    exitTimeframe: "1d", ...over,
  });
  const run = (ov: Any, over: Any = {}) => paint(store(bars, {
    symbol: "LTCUSDT",
    tptSetups: [{
      id: "ltc-1", symbol: "LTCUSDT", chartSymbol: "LTCUSDT", status: ov.status,
      createdAt: null, expiresAt: null, overlay: ov,
    }],
    ...over,
  }));

  test("waiting setup paints from its file geometry with no saved copy", () => {
    const r = run(overlay());
    near(stroke(r, "#ffffff", 1.5)[0].path, [[xOf(4), yOf(125)], [PANE_W, yOf(125)]]);
    near(stroke(r, "#7d8797", 2.5)[0].path, [[xOf(2), yOf(119)], [PANE_W, yOf(119)]]);
    expect(r.texts).toEqual(expect.arrayContaining(["Wait C+ 1d", "Exit C-"]));
    expect(run(overlay({ status: "trigger_retry" })).texts).toContain("Retry C+ 1d");
  });

  test("price-only entry starts at the matching ray, not the left edge", () => {
    const r = run(overlay({ entryLine: null, entryPrice: 125 }), { drawings: [h(1, 6, 125)] });
    expect(stroke(r, "#ffffff", 1.5).map((s: Any) => s.path[0][0])).toEqual([xOf(6), xOf(6)]);
  });

  test("live entry anchors at the fill, else at the entry line", () => {
    const live = { state: "live", status: "in_trade", entryPrice: 122 };
    const start = (ov: Any) => stroke(run(overlay(ov)), "#00e676", 2)[0].path[0][0];
    expect(start({ ...live, entryTime: epoch(10) })).toBeCloseTo(xOf(10), 6);
    expect(start(live)).toBeCloseTo(xOf(4), 6);
  });

  test("other tickers never paint, stale is labeled, size and P&L never appear", () => {
    expect(run(overlay(), { symbol: "ETHUSDT" }).texts).toEqual([]);
    const r = run(overlay(), { tptStale: true, toggles: on({ pnlQty: true }) });
    expect(r.texts).toContain("STALE");
    expect(r.texts.join(" ")).not.toMatch(/qty|USDT|%/);
  });
});

describe("exit pick limits the chart", () => {
  test("rays glow amber, the setup's own ray mutes, indicators and setups hide", () => {
    const S = store(bars, {
      midDots: computeMidDots(bars), fvgIdx: [{ start: 2, end: 19 }],
      drawings: [h(5, 4, 125), h(6, 8, 118)], setups: [setup({ tp: 135 })],
      exitPick: { kind: "existing", candidateId: null, setupId: 5 },
    });
    S.dataset.fvg = [{ start: iso(2), end: iso(19), lo: 118, hi: 121, bull: true, mitigated: false }];
    const r = paint(S);
    expect(r.strokes.map((s) => s.style)).toEqual(["rgba(209,212,220,0.35)", "rgba(255,183,77,0.85)"]);
    expect(dots(r.ops, 2.5)).toHaveLength(0);
    expect(r.fvgOps.filter((o) => o.clip)).toHaveLength(0);
    expect(r.texts).toEqual([]);
  });
});

describe("pane, axis and sharpness", () => {
  test("chart content clips to the pane; only axis labels paint outside", () => {
    const S = store(bars, {
      midDots: computeMidDots(bars), drawings: [h(5, 4, 125)],
      setups: [setup({ tp: 135, sl: 115 })], cursorX: xOf(3), cursorY: 300, hoverIdx: 3,
    });
    const r = paint(S);
    const outside = r.ops.filter((o) => !o.clip);
    expect(outside.length).toBeGreaterThan(0); // the cursor price label
    for (const o of outside) {
      expect(o.x ?? o.rect?.[0] ?? o.path![0]![0]!).toBeGreaterThanOrEqual(PANE_W);
    }
    for (const o of r.ops) if (o.clip) expect(o.clip).toEqual(CLIP);
  });

  test("date pill reads the bar slot, future slots included, inside the pane", () => {
    const at = (idx: number) =>
      paint(store(bars, { cursorX: xOf(idx), cursorY: 300, hoverIdx: idx }));
    expect(at(3).texts).toContain("Fri 04 Dec '26");
    expect(at(25).texts).toContain("Sat 26 Dec '26");
    const pill = at(0).ops.find((o) => o.op === "fillRect" && o.rect![3] === 20)!;
    expect(pill.rect![0]).toBe(0);
  });

  test("current price sits over the countdown in a two-line axis box", () => {
    const r = paint(store(bars));
    expect(r.label).toMatchObject({
      display: "block", height: "34px", left: `${PANE_W}px`, backgroundColor: "#26a69a",
    });
    expect(parseFloat(r.label.width!)).toBeLessThanOrEqual(AXIS_W);
    expect(r.priceText).toBe(last.close.toFixed(2));
    expect(r.countdown).toMatch(/\d\d:\d\d:\d\d$/);
  });

  test("tiny prices keep their decimals", () => {
    const tiny = [{ time: iso(0), open: 0.000004, high: 0.0000042, low: 0.0000039, close: 0.0000041 }];
    expect(paint(store(tiny, { precision: 10 })).priceText).toBe("0.0000041000");
  });

  test("canvas is sized in device pixels", () => {
    const { canvas } = paint(store(bars), 3);
    expect([canvas.width, canvas.height]).toEqual([WIDTH * 3, HEIGHT * 3]);
  });
});
