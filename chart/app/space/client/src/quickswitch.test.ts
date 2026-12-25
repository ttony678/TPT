// Slide-to-pick sequences (Tony Dec 24 2026, proposal Q1):
// press-slide-release, column above the thumb, switch on
// release only, slide away cancels, release on the current
// choice changes nothing, guards for drawing / TP-SL /
// exit picking / chart finger, second finger / hidden /
// rotation cancel, lost touch never chooses, normal and
// slow tap unchanged, mouse never slides (desktop).
// Timeframe rows bottom-to-top [1w,1d,4h,1h,30m]: higher
// timeframes away from the thumb (Tony's ordering change).
import { describe, expect, test } from "bun:test";
import {
  QS_HOLD_MS,
  QS_REST_MS,
  QS_ROW_H,
  QS_TICKER_CAP,
  qsDown,
  qsInterrupt,
  qsMove,
  qsRowAt,
  qsTickerRows,
  qsTick,
  qsUp,
  type QsG,
  type QsGeom,
} from "./quickswitch";

// Button top at y=800, column bottom just above it; rows
// 48px: 1w [752,800), 1d [704,752), 4h [656,704),
// 1h [608,656), 30m [560,608). Current tf 4h = index 2.
const geom: QsGeom = { left: 90, right: 150, bottom: 800, rowH: QS_ROW_H, count: 5 };
const CURRENT = 2;
const idle: QsG = { k: "idle" };
const down = (g: QsG, over: Partial<Parameters<typeof qsDown>[1]> = {}) =>
  qsDown(g, { id: 1, touch: true, x: 120, y: 820, now: 0, guard: "none", ...over });
const move = (g: QsG, x: number, y: number, now = 50) =>
  qsMove(g, { id: 1, x, y, now, geom });
const up = (g: QsG, x: number, y: number, over: Partial<Parameters<typeof qsUp>[1]> = {}) =>
  qsUp(g, { id: 1, x, y, geom, current: CURRENT, ...over });
const openBySlide = () => move(down(idle).g, 120, 780).g; // into 1w row

describe("row geometry", () => {
  test("1w nearest the thumb, 30m up top", () => {
    expect(qsRowAt(geom, 120, 799)).toBe(0);
    expect(qsRowAt(geom, 120, 753)).toBe(0);
    expect(qsRowAt(geom, 120, 752)).toBe(1);
    expect(qsRowAt(geom, 120, 751)).toBe(1);
    expect(qsRowAt(geom, 120, 680)).toBe(2);
    expect(qsRowAt(geom, 120, 632)).toBe(3);
    expect(qsRowAt(geom, 120, 584)).toBe(4);
    expect(qsRowAt(geom, 120, 560)).toBe(4);
  });
  test("overshoot past the top row still counts as 30m, far past cancels", () => {
    expect(qsRowAt(geom, 120, 540)).toBe(4);
    expect(qsRowAt(geom, 120, 500)).toBeNull();
  });
  test("sideways away and back on the button are the cancel zone", () => {
    expect(qsRowAt(geom, 30, 680)).toBeNull();
    expect(qsRowAt(geom, 220, 680)).toBeNull();
    expect(qsRowAt(geom, 70, 680)).toBe(2); // within slack
    expect(qsRowAt(geom, 120, 800)).toBe(0); // no dead gap above button
    expect(qsRowAt(geom, 120, 801)).toBeNull();
    expect(qsRowAt(geom, 120, 850)).toBeNull();
  });
  test("garbage coords never highlight", () => {
    expect(qsRowAt(geom, NaN, 680)).toBeNull();
    expect(qsRowAt(geom, 120, Infinity)).toBeNull();
  });
});

describe("tap stays a tap", () => {
  test("quick release on the button", () => {
    const r = up(down(idle).g, 120, 820);
    expect(r.effect).toBe("tap");
    expect(r.suppressClick).toBe(false);
    expect(r.g.k).toBe("idle");
  });
  test("slow tap under the hold threshold, small drift", () => {
    let g = down(idle).g;
    g = move(g, 124, 812, 200).g; // 8px up: no open
    expect(g.k).toBe("pressed");
    expect(qsTick(g, { now: QS_HOLD_MS - 1, x: 124, y: 812, geom }).effect).toBe("ignore");
    expect(up(g, 124, 812).effect).toBe("tap");
  });
  test("hold opens, release on the button without sliding is still a tap", () => {
    const t = qsTick(down(idle).g, { now: QS_HOLD_MS, x: 120, y: 820, geom });
    expect(t.effect).toBe("open");
    expect(t.g.k === "open" && t.g.highlight).toBeNull();
    const r = up(t.g, 120, 820);
    expect(r.effect).toBe("tap");
    expect(r.suppressClick).toBe(false);
  });
  test("mouse never slides (desktop unchanged)", () => {
    const r = down(idle, { touch: false });
    expect(r.effect).toBe("ignore");
    expect(r.g.k).toBe("idle");
  });
});

describe("slide to switch", () => {
  test("slide up 10px opens on the row under the thumb", () => {
    const r = move(down(idle).g, 120, 780);
    expect(r.effect).toBe("open");
    expect(r.g.k === "open" && r.g.highlight).toBe(0); // 1w
  });
  test("every timeframe reachable in one press-slide-release", () => {
    const ys = [776, 728, 680, 632, 584];
    ys.forEach((y, i) => {
      let g = down(idle).g;
      g = move(g, 120, 780).g;
      g = move(g, 120, y, 80).g;
      const r = up(g, 120, y);
      expect(r.index).toBe(i);
      expect(r.effect).toBe(i === CURRENT ? "keep" : "choose");
      expect(r.suppressClick).toBe(true);
    });
  });
  test("sliding across every row switches only once, on release", () => {
    let g = openBySlide();
    for (const y of [728, 680, 632, 584, 632]) {
      const r = move(g, 120, y, 90);
      expect(r.effect).not.toBe("choose" as never);
      g = r.g;
    }
    const r = up(g, 120, 632);
    expect(r.effect).toBe("choose");
    expect(r.index).toBe(3);
    // Machine is idle after: a stray second up chooses nothing.
    expect(up(r.g, 120, 632).effect).toBe("ignore");
  });
  test("release point decides, not the last move", () => {
    let g = openBySlide();
    g = move(g, 120, 680, 80).g; // highlight 4h (current)
    const r = up(g, 120, 584); // released over 30m
    expect(r.effect).toBe("choose");
    expect(r.index).toBe(4);
  });
  test("release on the current choice changes nothing", () => {
    let g = openBySlide();
    g = move(g, 120, 680, 80).g;
    const r = up(g, 120, 680);
    expect(r.effect).toBe("keep");
    expect(r.index).toBe(CURRENT);
    expect(r.suppressClick).toBe(true);
  });
});

describe("not switching", () => {
  test("slide away sideways and release cancels", () => {
    let g = openBySlide();
    g = move(g, 260, 680, 80).g;
    expect(g.k === "open" && g.highlight).toBeNull();
    const r = up(g, 260, 680);
    expect(r.effect).toBe("cancel");
    expect(r.suppressClick).toBe(true);
  });
  test("slide up then back down to the button and release cancels", () => {
    const r = up(openBySlide(), 120, 820);
    expect(r.effect).toBe("cancel");
    expect(r.suppressClick).toBe(true);
  });
  test("lost touch (pointercancel) never chooses, open or pressed", () => {
    expect(up(openBySlide(), 120, 584, { lost: true }).effect).toBe("cancel");
    expect(up(down(idle).g, 120, 820, { lost: true }).effect).toBe("cancel");
  });
  test("second finger / hidden / rotation interrupt, next touch normal", () => {
    const r = qsInterrupt(openBySlide());
    expect(r.effect).toBe("cancel");
    expect(r.suppressClick).toBe(true);
    expect(r.g.k).toBe("idle");
    const g = move(down(r.g).g, 120, 584).g;
    expect(up(g, 120, 584).effect).toBe("choose");
    expect(qsInterrupt(idle).effect).toBe("ignore");
  });
  test("another pointer's move/up cannot drive the slide", () => {
    const g = openBySlide();
    expect(qsMove(g, { id: 2, x: 120, y: 584, now: 60, geom }).effect).toBe("ignore");
    expect(up(g, 120, 584, { id: 2 }).effect).toBe("ignore");
    expect(down(g, { id: 2 }).effect).toBe("ignore");
  });
});

describe("guards", () => {
  test("drawing: slide shows the notice once, never opens, release swallowed", () => {
    let g = down(idle, { guard: "drawing" }).g;
    expect(g.k).toBe("blocked");
    const r1 = move(g, 120, 780);
    expect(r1.effect).toBe("notice-drawing");
    g = move(r1.g, 120, 584, 90).g;
    expect(g.k).toBe("blocked");
    const r = up(g, 120, 584);
    expect(r.effect).toBe("cancel");
    expect(r.suppressClick).toBe(true);
  });
  test("drawing: holding is also an attempt; plain tap still falls through", () => {
    const g = down(idle, { guard: "drawing" }).g;
    expect(qsTick(g, { now: QS_HOLD_MS, x: 120, y: 820, geom }).effect).toBe("notice-drawing");
    const tap = up(down(idle, { guard: "drawing" }).g, 120, 820);
    expect(tap.effect).toBe("tap");
    expect(tap.suppressClick).toBe(false);
  });
  test("drawing: tap held past one 40ms tick but under the hold stays a tap", () => {
    // Regression: qsTick's blocked case had no hold check
    // and App ticks every 40ms, so any tap held over 40ms
    // while drawing noticed and was swallowed.
    let g = down(idle, { guard: "drawing", now: 1000 }).g;
    for (const now of [1040, 1080, 1000 + QS_HOLD_MS - 1]) {
      const r = qsTick(g, { now, x: 120, y: 820, geom });
      expect(r.effect).toBe("ignore");
      g = r.g;
    }
    const tap = up(g, 120, 820);
    expect(tap.effect).toBe("tap");
    expect(tap.suppressClick).toBe(false);
  });
  test("drawing: hold notice fires once at the threshold, release swallowed", () => {
    let g = down(idle, { guard: "drawing" }).g;
    g = qsTick(g, { now: QS_HOLD_MS - 1, x: 120, y: 820, geom }).g;
    const r = qsTick(g, { now: QS_HOLD_MS, x: 120, y: 820, geom });
    expect(r.effect).toBe("notice-drawing");
    expect(qsTick(r.g, { now: QS_HOLD_MS + 40, x: 120, y: 820, geom }).effect).toBe("ignore");
    const release = up(r.g, 120, 820);
    expect(release.effect).toBe("cancel");
    expect(release.suppressClick).toBe(true);
  });
  test("TP/SL or exit picking: cannot start, no notice", () => {
    let g = down(idle, { guard: "picking" }).g;
    expect(move(g, 120, 584).effect).toBe("ignore");
    g = move(g, 120, 584).g;
    expect(up(g, 120, 584).effect).toBe("cancel");
  });
  test("finger already on the chart: cannot start", () => {
    let g = down(idle, { guard: "chart-busy" }).g;
    g = move(g, 120, 584).g;
    expect(g.k).toBe("blocked");
    expect(up(g, 120, 584).effect).toBe("cancel");
  });
});

describe("rest to preload (Q3 hook)", () => {
  test("resting 150ms on a row fires once; sliding past fires none", () => {
    let g = openBySlide(); // highlight 1w at t=50
    expect(qsTick(g, { now: 50 + QS_REST_MS - 1, x: 120, y: 780, geom }).effect).toBe("ignore");
    const r = qsTick(g, { now: 50 + QS_REST_MS, x: 120, y: 780, geom });
    expect(r.effect).toBe("rest");
    expect(qsTick(r.g, { now: 50 + QS_REST_MS + 500, x: 120, y: 780, geom }).effect).toBe("ignore");
    // Fast pass across rows: highlight keeps resetting the clock.
    g = openBySlide();
    g = move(g, 120, 728, 100).g;
    g = move(g, 120, 680, 150).g;
    expect(qsTick(g, { now: 200, x: 120, y: 680, geom }).effect).toBe("ignore");
  });
});

describe("ticker slide rows (Q3)", () => {
  // Favorites list order is core's; Tony's inverted order
  // puts item #1 (BTC) nearest the thumb, list reads
  // upward, "All tickers" on top. Column bottom y=800,
  // 6 rows: BTC [752,800) ... MES1! [560,608),
  // All tickers [512,560).
  const FAVS = ["BTCUSDT", "ETHUSDT", "LTCUSDT", "XRPUSDT", "MES1!"];
  const rows = qsTickerRows(FAVS);
  const tGeom: QsGeom = { left: 4, right: 136, bottom: 800, rowH: QS_ROW_H, count: rows.length };
  const tMove = (g: QsG, x: number, y: number, now = 50) =>
    qsMove(g, { id: 1, x, y, now, geom: tGeom });
  const tUp = (g: QsG, x: number, y: number, current: number) =>
    qsUp(g, { id: 1, x, y, geom: tGeom, current });

  test("item #1 nearest the thumb, All tickers on top, short labels", () => {
    expect(rows.map((r) => r.label)).toEqual(["BTC", "ETH", "LTC", "XRP", "MES1!", "All tickers"]);
    expect(rows.map((r) => r.symbol)).toEqual([...FAVS, null]);
    expect(qsRowAt(tGeom, 60, 776)).toBe(0); // BTC
    expect(qsRowAt(tGeom, 60, 536)).toBe(5); // All tickers
    expect(qsRowAt(tGeom, 60, 500)).toBe(5); // overshoot still All tickers
    expect(qsRowAt(tGeom, 60, 470)).toBeNull(); // far past cancels
  });
  test("every favorite and All tickers reachable in one slide", () => {
    const ys = [776, 728, 680, 632, 584, 536];
    ys.forEach((y, i) => {
      let g = down(idle, { x: 60 }).g;
      g = tMove(g, 60, 776).g;
      g = tMove(g, 60, y, 80).g;
      const r = tUp(g, 60, y, 2); // current LTC
      expect(r.index).toBe(i);
      expect(r.effect).toBe(i === 2 ? "keep" : "choose");
      expect(r.suppressClick).toBe(true);
    });
  });
  test("current ticker not a favorite: no keep, every release chooses", () => {
    let g = down(idle, { x: 60 }).g;
    g = tMove(g, 60, 776).g;
    const r = tUp(g, 60, 776, FAVS.indexOf("DOGEUSDT"));
    expect(r.effect).toBe("choose");
    expect(r.index).toBe(0);
  });
  test("resting on a favorite preloads once; fast pass preloads none", () => {
    let g = down(idle, { x: 60 }).g;
    g = tMove(g, 60, 728, 50).g; // open on ETH
    expect(qsTick(g, { now: 50 + QS_REST_MS - 1, x: 60, y: 728, geom: tGeom }).effect).toBe("ignore");
    const r = qsTick(g, { now: 50 + QS_REST_MS, x: 60, y: 728, geom: tGeom });
    expect(r.effect).toBe("rest");
    expect(r.g.k === "open" && r.g.highlight).toBe(1);
    // Sliding quickly across every row: clock keeps resetting.
    g = down(idle, { x: 60 }).g;
    g = tMove(g, 60, 776, 0).g;
    for (const [y, t] of [[728, 40], [680, 80], [632, 120], [584, 160]] as const)
      g = tMove(g, 60, y, t).g;
    expect(qsTick(g, { now: 200, x: 60, y: 584, geom: tGeom }).effect).toBe("ignore");
  });
});

describe("ticker slide column cap (W2)", () => {
  test("cap at 7 symbols + All tickers", () => {
    expect(QS_TICKER_CAP).toBe(7);
    const tenFavs = Array.from({ length: 10 }, (_, i) => `SYM${i}USDT`);
    const rows = qsTickerRows(tenFavs);
    expect(rows.length).toBe(8); // 7 + All tickers
    expect(rows[7]!.symbol).toBeNull();
    expect(rows[7]!.label).toBe("All tickers");
    // First 7 symbols preserved in order.
    for (let i = 0; i < 7; i++) {
      expect(rows[i]!.symbol).toBe(tenFavs[i]!);
    }
  });
  test("fewer than 7 shows all + All tickers", () => {
    const favs = ["BTCUSDT", "ETHUSDT", "LTCUSDT", "XRPUSDT", "MES1!"];
    const rows = qsTickerRows(favs);
    expect(rows.length).toBe(6); // 5 + All tickers
  });
});
