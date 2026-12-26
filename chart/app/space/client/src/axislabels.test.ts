// Axis label stacking (Tony Dec 20 2026, TV screenshot): no
// axis price may overlap another; labels stack in price order
// and only pass each other when the price actually crosses.
import { describe, expect, test } from "bun:test";
import {
  alignLibraryLabels,
  axisLabelBoxWidth,
  axisMinimumWidth,
  axisBoundaryX,
  AXIS_LABEL_LEFT,
  AXIS_LABEL_TEXT_LEFT,
  planLibraryLabels,
  stackAxisLabels,
  type AxisLabelSpot,
  type LibraryLabelSpot,
} from "./axislabels";

const H = 18;
const label = (price: number, y: number, height = H): AxisLabelSpot => ({
  price,
  y,
  height,
});

// No two boxes overlap, and centers run in price order.
function expectStacked(
  labels: AxisLabelSpot[],
  centers: number[],
  fixed?: { price: number; y: number; height: number }[],
) {
  const boxes = labels.map((l, i) => ({
    price: l.price,
    top: (centers[i] ?? 0) - l.height / 2,
    bottom: (centers[i] ?? 0) + l.height / 2,
  }));
  for (const f of fixed ?? [])
    boxes.push({
      price: f.price,
      top: f.y - f.height / 2,
      bottom: f.y + f.height / 2,
    });
  boxes.sort((a, b) => a.top - b.top);
  for (let i = 0; i + 1 < boxes.length; i++) {
    const a = boxes[i];
    const b = boxes[i + 1];
    if (!a || !b) continue;
    expect(a.bottom).toBeLessThanOrEqual(b.top + 1e-9);
    // Distinct prices: higher price sits above lower.
    if (a.price !== b.price) expect(a.price).toBeGreaterThan(b.price);
  }
}

describe("stackAxisLabels", () => {
  test("lone label stays on its price", () => {
    expect(stackAxisLabels([label(100, 300)], 600, [])).toEqual([300]);
  });

  test("far apart labels do not move", () => {
    const labels = [label(110, 200), label(90, 400)];
    expect(stackAxisLabels(labels, 600, [])).toEqual([200, 400]);
  });

  test("colliding pair stacks flush, splitting displacement", () => {
    // Entry 46375.1 and TP 47442.6 a few px apart on a zoomed
    // out axis: neither may cover the other.
    const labels = [label(47442.6, 296), label(46375.1, 304)];
    const centers = stackAxisLabels(labels, 600, []);
    expectStacked(labels, centers);
    // Cluster centered on the pair's mean ideal (300).
    expect(((centers[0] ?? 0) + (centers[1] ?? 0)) / 2).toBeCloseTo(300);
    expect((centers[1] ?? 0) - (centers[0] ?? 0)).toBeCloseTo(H + 1);
  });

  test("order follows price, not input order", () => {
    const labels = [label(90, 302), label(110, 298), label(100, 300)];
    const centers = stackAxisLabels(labels, 600, []);
    expectStacked(labels, centers);
    expect(centers[1]).toBeLessThan(centers[2] ?? 0);
    expect(centers[2]).toBeLessThan(centers[0] ?? 0);
  });

  test("equal prices stack in input order, never pass", () => {
    const labels = [label(100, 300), label(100, 300)];
    const centers = stackAxisLabels(labels, 600, []);
    expectStacked(labels, centers);
    expect(centers[0]).toBeLessThan(centers[1] ?? 0);
  });

  test("cursor only passes entry when its price crosses", () => {
    const entry = label(46375.1, 300);
    const above = stackAxisLabels([entry, label(46400, 302)], 600, []);
    expect(above[1]).toBeLessThan(above[0] ?? 0);
    const below = stackAxisLabels([entry, label(46350, 298)], 600, []);
    expect(below[1]).toBeGreaterThan(below[0] ?? 0);
  });

  test("fixed last-price label is never overlapped or crossed", () => {
    const fixed = { price: 46393.46, y: 300, height: 20 };
    // TP above last, entry just below last, cursor on last.
    const labels = [label(47442.6, 292), label(46375.1, 306), label(46393.46, 300, 20)];
    const centers = stackAxisLabels(labels, 600, [fixed]);
    expectStacked(labels, centers, [fixed]);
    expect(centers[0]).toBeLessThan(300);
    expect(centers[1]).toBeGreaterThan(300);
    expect(centers[2]).toBeGreaterThan(300);
  });

  test("painted label stacks between last price and entry", () => {
    // Tony Dec 20 2026 screenshot shape: a painted label
    // priced under the last price and over the entry, all
    // within a few px: below last, above entry, no overlap.
    const fixed = { price: 46531.86, y: 300, height: 17 };
    const labels = [label(46450, 306, 17), label(46375.1, 312, 17)];
    const centers = stackAxisLabels(labels, 600, [fixed]);
    expectStacked(labels, centers, [fixed]);
    expect(centers[0]).toBeGreaterThan(300);
    expect(centers[0]).toBeLessThan(centers[1] ?? 0);
  });

  test("painted labels respect every library label", () => {
    // Library labels (last price, white ray, blue entry) are
    // price lines now; painted cursor labels stack in the
    // band their price falls in, never over a library box.
    const fixed = [
      { price: 46531.86, y: 300, height: 17 },
      { price: 46375.1, y: 340, height: 17 },
      { price: 46337.31, y: 380, height: 17 },
    ];
    // TP just above last, cursor between entry and ray.
    const labels = [label(47442.6, 296, 17), label(46350, 362, 17)];
    const centers = stackAxisLabels(labels, 600, fixed);
    expectStacked(labels, centers, fixed);
    expect(centers[0]).toBeLessThan(300);
    expect(centers[1]).toBeGreaterThan(340);
    expect(centers[1]).toBeLessThan(380);
  });

  test("painted labels respect TP/SL library labels", () => {
    // Tony Dec 20 2026 "Apply to Tp sl lines?": TP (green)
    // and SL (red) are library price lines like entry/rays,
    // so they join the fixed set; painted cursor labels
    // priced between TP and last, and between last and SL,
    // stack in their bands without covering any of them.
    const fixed = [
      { price: 47442.6, y: 260, height: 17 },
      { price: 46531.86, y: 300, height: 17 },
      { price: 45500, y: 340, height: 17 },
    ];
    const labels = [label(47000, 282, 17), label(46000, 318, 17)];
    const centers = stackAxisLabels(labels, 600, fixed);
    expectStacked(labels, centers, fixed);
    expect(centers[0]).toBeGreaterThan(260);
    expect(centers[0]).toBeLessThan(300);
    expect(centers[1]).toBeGreaterThan(300);
    expect(centers[1]).toBeLessThan(340);
  });

  test("overlapping library labels merge into one obstacle", () => {
    // Ray priced a hair under last price: their true boxes
    // overlap (the library align pass displaces them apart
    // on screen). A cursor priced between them must stack
    // clear of the union, never over either box.
    const fixed = [
      { price: 46531.86, y: 300, height: 17 },
      { price: 46520, y: 304, height: 17 },
    ];
    const labels = [label(46525, 302, 17)];
    const centers = stackAxisLabels(labels, 600, fixed);
    const top = (centers[0] ?? 0) - 17 / 2;
    const bottom = (centers[0] ?? 0) + 17 / 2;
    // Union box is 291.5..312.5; cursor sits wholly outside.
    expect(bottom <= 291.5 + 1e-9 || top >= 312.5 - 1e-9).toBe(true);
  });

  test("off-pane label clamps to the edge and pushes its neighbor", () => {
    const labels = [label(60000, -400), label(59000, 14)];
    const centers = stackAxisLabels(labels, 600, []);
    expectStacked(labels, centers);
    expect((centers[0] ?? 0) - H / 2).toBeGreaterThanOrEqual(0);
  });

  test("stack at the bottom edge stays in the pane", () => {
    const labels = [label(110, 588), label(100, 594), label(90, 700)];
    const centers = stackAxisLabels(labels, 600, []);
    expectStacked(labels, centers);
    expect((centers[2] ?? 0) + H / 2).toBeLessThanOrEqual(600);
  });

  test("stack taller than the room spills, never overlaps", () => {
    const labels = [label(130, 30), label(120, 32), label(110, 34), label(100, 36)];
    const centers = stackAxisLabels(labels, 60, []);
    expectStacked(labels, centers);
  });

  test("above-fixed stack spills up, never over the fixed label", () => {
    const fixed = { price: 100, y: 40, height: 20 };
    const labels = [label(130, 28), label(120, 30), label(110, 32)];
    const centers = stackAxisLabels(labels, 600, [fixed]);
    expectStacked(labels, centers, [fixed]);
  });

  test("two-line current-price box stacks clear of the entry", () => {
    // LTC live: entry 42.66 library label, current price
    // 42.60 a few px under it, 34px price+countdown box
    // (Tony Dec 20 2026 TV screenshot). The box slots under
    // the entry, never covering it, price order kept.
    const fixed = { price: 42.66, y: 300, height: 17 };
    const labels = [label(42.6, 306, 34)];
    const centers = stackAxisLabels(labels, 600, [fixed]);
    expectStacked(labels, centers, [fixed]);
    expect((centers[0] ?? 0) - 17).toBeGreaterThanOrEqual(300 + 17 / 2);
  });

  test("two-line box clamps inside the pane when price is off-scale", () => {
    // Panned so the current price is above the pane: the
    // countdown box pins to the top edge, fully visible.
    const centers = stackAxisLabels([label(50, -120, 34)], 600, []);
    expect(centers[0]).toBe(17);
    const bottom = stackAxisLabels([label(50, 720, 34)], 600, []);
    expect(bottom[0]).toBe(600 - 17);
  });
});

// Current-price box geometry (Tony Dec 21 2026 screenshots:
// 41.61 / 04:05:22 text sat left of the TP 43.90 / entry
// 42.66 labels and the red box filled the axis with empty
// space right of the countdown; then the hugging box sat
// right of TP/entry, "a pixel or so to the right"): box
// left edge is the axis boundary exactly like the library
// labels, text at axis+10, box hugs the widest line.
describe("axisLabelBoxWidth", () => {
  test("box starts on the axis boundary, text at axis+10", () => {
    expect(AXIS_LABEL_LEFT).toBe(0);
    expect(AXIS_LABEL_TEXT_LEFT).toBe(10);
    // DOM padding-left is text-left minus box-left.
    expect(AXIS_LABEL_TEXT_LEFT - AXIS_LABEL_LEFT).toBe(10);
  });

  test("left edge matches the library axis on odd widths", () => {
    // Library floors chart width to even: a 393px phone
    // gets a 392px chart, so the axis boundary (and the
    // TP/entry label left edges) sit at 392 - 78, not
    // 393 - 78. Even widths are unaffected.
    expect(axisBoundaryX(393, 78)).toBe(314);
    expect(axisBoundaryX(392, 78)).toBe(314);
    expect(axisBoundaryX(394, 78)).toBe(316);
  });

  test("daily countdown box hugs its text, not the axis", () => {
    // "04:05:22" measures ~50px at the 12px axis font in a
    // 78px axis: box is text+16, trimming the empty right.
    expect(axisLabelBoxWidth(50, 78)).toBe(66);
    expect(axisLabelBoxWidth(50.2, 78)).toBe(67);
  });

  test("long line caps inside the axis", () => {
    expect(axisLabelBoxWidth(90, 78)).toBe(78);
    expect(axisLabelBoxWidth(50, 0)).toBe(0);
  });
});

// Library aligned centers (Tony Dec 20 2026: "It's
// overlapping the entry label"): obstacles carry where
// alignLabels paints, not the true price y, and a label the
// library leaves overlapping (pane-center straddle) demotes
// to the painted stack instead of covering the entry.
describe("alignLibraryLabels / planLibraryLabels", () => {
  const spot = (
    key: string,
    price: number,
    y: number,
    demotable = true,
    priority = 2,
  ): LibraryLabelSpot => ({ key, price, y, height: 17, demotable, priority });

  test("bottom-half stack displaces down from true y, flush", () => {
    // Temp BTC setup zoomed out: TP/current/entry/SL/ray
    // true ys a few px apart in the bottom half; the library
    // anchors TP and pushes the rest down flush, entry far
    // below its true y.
    const labels = [
      spot("tp:2", 46900, 430, true, 2),
      spot("last", 46777.96, 433, false, 0),
      spot("entry:2", 46700, 435, true, 1),
      spot("sl:2", 46500, 440, true, 2),
      spot("ray:9", 46337.31, 444, true, 3),
    ];
    const centers = alignLibraryLabels(labels, 600);
    expect(centers).toEqual([430, 447, 464, 481, 498]);
  });

  test("top-half stack displaces up from true y, flush", () => {
    const labels = [
      spot("tp:2", 46900, 156, true, 2),
      spot("last", 46746.86, 160, false, 0),
      spot("entry:2", 46700, 162, true, 1),
    ];
    expect(alignLibraryLabels(labels, 600)).toEqual([128, 145, 162]);
  });

  test("painted cursor clears the displaced entry box", () => {
    // Cursor priced between SL and ray in the zoomed-out
    // stack: stacking around true-price boxes put it on the
    // displaced entry; aligned obstacles keep it clear of
    // every library box.
    const labels = [
      spot("tp:2", 46900, 430, true, 2),
      spot("last", 46777.96, 433, false, 0),
      spot("entry:2", 46700, 435, true, 1),
      spot("sl:2", 46500, 440, true, 2),
      spot("ray:9", 46337.31, 444, true, 3),
    ];
    const plan = planLibraryLabels(labels, 600);
    expect(plan.demoted).toEqual([]);
    const fixed = plan.kept.map((l) => ({
      price: l.price,
      y: l.center,
      height: l.height,
    }));
    const cursor = [label(46400, 442, 17)];
    const centers = stackAxisLabels(cursor, 600, fixed);
    const top = (centers[0] ?? 0) - 17 / 2;
    const bottom = (centers[0] ?? 0) + 17 / 2;
    for (const f of fixed) {
      expect(bottom <= f.y - f.height / 2 + 1e-9 || top >= f.y + f.height / 2 - 1e-9).toBe(
        true,
      );
    }
  });

  test("center-straddle overlap demotes SL, entry stays library", () => {
    // Entry just above the pane center, SL just below it,
    // 8px apart: alignLabels splits at the center and never
    // checks the pair, so the boxes overlap. SL demotes;
    // entry (protected) keeps its library label.
    const labels = [
      spot("entry:2", 46700, 296, true, 1),
      spot("sl:2", 46500, 304, true, 2),
    ];
    expect(alignLibraryLabels(labels, 600)).toEqual([296, 304]);
    const plan = planLibraryLabels(labels, 600);
    expect(plan.kept.map((l) => l.key)).toEqual(["entry:2"]);
    expect(plan.demoted.map((l) => l.key)).toEqual(["sl:2"]);
    // Demoted SL paints clear of the entry box, under it.
    const fixed = plan.kept.map((l) => ({
      price: l.price,
      y: l.center,
      height: l.height,
    }));
    const centers = stackAxisLabels([label(46500, 304, 17)], 600, fixed);
    expect((centers[0] ?? 0) - 17 / 2).toBeGreaterThanOrEqual(296 + 17 / 2);
  });

  test("entry straddling last price demotes entry, last never", () => {
    const labels = [
      spot("last", 46746.86, 304, false, 0),
      spot("entry:2", 46700, 296, true, 1),
    ];
    const plan = planLibraryLabels(labels, 600);
    expect(plan.kept.map((l) => l.key)).toEqual(["last"]);
    expect(plan.demoted.map((l) => l.key)).toEqual(["entry:2"]);
  });

  test("no overlap keeps every library label", () => {
    const labels = [
      spot("tp:2", 46900, 200, true, 2),
      spot("entry:2", 46700, 260, true, 1),
      spot("sl:2", 46500, 340, true, 2),
    ];
    const plan = planLibraryLabels(labels, 600);
    expect(plan.demoted).toEqual([]);
    expect(plan.kept.map((l) => l.center)).toEqual([200, 260, 340]);
  });
});

describe("axisMinimumWidth", () => {
  test("sub-weekly countdown reclaims the fixed 78 reserve", () => {
    // HH:MM:SS ~50px at 12px: box 66, not 78.
    expect(axisMinimumWidth(50)).toBe(66);
    expect(axisMinimumWidth(50.2)).toBe(68);
  });
  test("weekly countdown caps at 78, font shrinks instead", () => {
    expect(axisMinimumWidth(68)).toBe(78);
    expect(axisMinimumWidth(90)).toBe(78);
  });
  test("floor keeps tick labels readable, result even", () => {
    expect(axisMinimumWidth(10)).toBe(56);
    expect(axisMinimumWidth(51)).toBe(68);
  });
});
