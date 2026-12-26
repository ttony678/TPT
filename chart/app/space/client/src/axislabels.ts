// Price-axis label stacking (Tony Dec 20 2026, TradingView
// screenshot): axis prices respect each other, no label may
// overlap another. Labels stack flush in price order, higher
// price above lower, and a label only moves past another when
// its price is actually greater or less. Pure so the stacking
// decisions unit-test like cursor.ts / pick.ts; App.tsx
// collects the labels it paints itself (cursor/snap,
// off-pane fallbacks for entry, live TP/SL, and the TP/SL
// pick, plus the two-line current-price box; horizontal-ray,
// entry, and TP/SL labels are library price lines) and
// paints them at the centers returned here.
//
// The library's own labels cannot move (the ray/entry/TP/SL
// price-line labels, Tony Dec 20 2026 "reuse library objects
// when possible"), so they enter as fixed obstacles: a
// painted label stacks in the band its price falls in, above
// a library label priced below it and below one priced
// at/above it, exactly the order TV shows around its
// last-price label. The last price itself is painted now
// (Tony Dec 20 2026: two-line price-over-countdown box in
// the axis, library label single-line only), a 34px painted
// label stacking by the same rules. Library labels priced
// within a
// box height of each other merge into one obstacle spanning
// both boxes; a painted label priced between two merged
// library labels stacks clear of the union (nearer side)
// instead of overlapping either. Axis tick labels stay under
// the opaque label boxes.
//
// The obstacles must sit where the library actually paints
// them, not at their true price y (Tony Dec 20 2026: "It's
// overlapping the entry label"): alignLabels displaces a
// colliding stack away from the pane center, so a painted
// cursor label stacking around true-price boxes could land
// on the displaced entry box. alignLibraryLabels replicates
// that pass (lightweight-charts 4.2 _fixLabelOverlap /
// recalculateOverlapping) so obstacles carry aligned centers.
// The library pass itself leaves one overlap: it splits
// labels at the pane center and never checks the pair
// straddling it, so two labels a few px apart across the
// center paint over each other. planLibraryLabels detects
// any overlap the aligned centers still have and demotes
// the less protected of our labels (entry protected over
// TP/SL/pick over ray) to the
// painted stack, which then slots it clear of every kept
// library box. Normally nothing demotes and every label
// stays a library price line.

// Library label geometry (lightweight-charts 4.2
// PriceAxisViewRenderer at the 12px axis font): the axis
// renderer has separatorVisible false, so horzBorder is 0
// and the box starts exactly on the axis boundary
// (xInside 0, covering the separator), text at axis+10
// (tick 5 + inner padding 5), box width text+16
// (borderSize 1 + tick/inner/outer 5 each), right corners
// rounded r2. Painted labels and the two-line
// current-price DOM box share these so their left edges
// and text align exactly with the library TP/entry labels
// and the shading hugs the text instead of filling the
// axis (Tony Dec 21 2026 screenshots: current price text
// sat left of TP/entry with empty space right of the
// countdown, then the red box sat a pixel or so right of
// TP/entry -- the assumed axis+1 box / axis+11 text was
// 1px too far right, and axisBoundaryX below accounts
// for the second pixel on odd-width screens).
export const AXIS_LABEL_LEFT = 0;
export const AXIS_LABEL_TEXT_LEFT = 10;
export const AXIS_LABEL_BOX_EXTRA = 16;

// Axis boundary x in container coords, where library
// label boxes start (add AXIS_LABEL_LEFT for a box's left
// edge). The library floors its chart width to even
// (suggestChartSize), so on an odd-width container (393px
// phone) its axis starts 1px left of containerWidth -
// axisW; using the raw container width put the
// current-price box 1px right of the library TP/entry
// labels there (2px with the old axis+1 inset, Tony
// Dec 21 2026 screenshot at 3x: red left edge 6 device
// px right of green/blue).
export function axisBoundaryX(containerWidth: number, axisW: number): number {
  const chartW = Math.floor(containerWidth);
  return chartW - (chartW % 2) - axisW;
}

// Box width for a label whose widest line measures
// textWidth, capped inside the axis.
// Axis minimum width (Tony Dec 25 2026 screenshot: wide
// gutter, labels left-aligned in unused space). The fixed
// 78px minimum reserved room for the weekly countdown on
// every timeframe; only the countdown pill needs more than
// the library's own tick-label width, so the minimum is
// the measured countdown box for the current timeframe
// (HH:MM:SS box ~66px), capped at the old 78 where the
// weekly text shrinks a font step instead. Long prices
// still widen past this via the library optimal width.
// Even, matching the library's suggestPriceScaleWidth.
export const AXIS_MIN_WIDTH_FLOOR = 56;
export const AXIS_MIN_WIDTH_CAP = 78;
export function axisMinimumWidth(countdownTextWidth: number): number {
  const box = Math.ceil(countdownTextWidth) + AXIS_LABEL_BOX_EXTRA;
  const clamped = Math.max(
    AXIS_MIN_WIDTH_FLOOR,
    Math.min(AXIS_MIN_WIDTH_CAP, box),
  );
  return clamped + (clamped % 2);
}

export function axisLabelBoxWidth(textWidth: number, axisW: number): number {
  return Math.max(
    0,
    Math.min(axisW - AXIS_LABEL_LEFT, Math.ceil(textWidth) + AXIS_LABEL_BOX_EXTRA),
  );
}

export interface AxisLabelSpot {
  price: number;
  // Ideal center y: the label's price projected on the axis,
  // before clamping/stacking.
  y: number;
  height: number;
}

export interface FixedAxisLabel {
  price: number;
  // Center y of the immovable label (library price-line
  // label at its aligned center).
  y: number;
  height: number;
}

// Flush stack with a hairline between boxes so same-color
// neighbors (TP green beside pick green) still read as two.
const GAP = 1;

interface Item extends AxisLabelSpot {
  idx: number;
  ideal: number;
}

interface Cluster {
  items: Item[];
  totalH: number;
  // Top y of the stacked cluster.
  top: number;
}

// Least-squares top for a cluster: each label wants its ideal
// center, offsets inside the stack are fixed, so the best top
// is the mean of (ideal - offset). A colliding pair therefore
// splits the displacement instead of one label shoving the
// other off its line.
function clusterTop(items: Item[], boundTop: number, boundBottom: number): number {
  let totalH = 0;
  let sum = 0;
  let off = 0;
  for (let i = 0; i < items.length; i++) {
    const it = items[i];
    if (!it) continue;
    if (i > 0) off += GAP;
    totalH += it.height + (i > 0 ? GAP : 0);
    sum += it.ideal - (off + it.height / 2);
    off += it.height;
  }
  const want = items.length ? sum / items.length : boundTop;
  // Bounds arrive pre-relaxed by stackGroup when the stack
  // cannot fit, so this clamp never forces an overlap.
  return Math.max(boundTop, Math.min(want, boundBottom - totalH));
}

function stackGroup(
  items: Item[],
  boundTop: number,
  boundBottom: number,
  // Hard bounds face the fixed label and never relax; pane
  // edges are soft and only give way when the stack cannot
  // fit, spilling off-pane rather than overlapping.
  hardTop: boolean,
  hardBottom: boolean,
  centers: number[],
): void {
  if (items.length === 0) return;
  const totalH =
    items.reduce((s, it) => s + it.height, 0) + GAP * (items.length - 1);
  let top = boundTop;
  let bottom = boundBottom;
  if (totalH > bottom - top) {
    const overflow = totalH - (bottom - top);
    if (hardTop === hardBottom) {
      // Neither bound hard (open pane), or both hard (band
      // between two library labels too narrow for the stack):
      // spill evenly both ways rather than covering one
      // library label whole. The both-hard case only arises
      // when library labels sit barely a box apart; their own
      // align pass has already displaced them, so the painted
      // overlap is smaller than this model fears.
      top -= overflow / 2;
      bottom += overflow / 2;
    } else if (hardBottom) {
      top = bottom - totalH;
    } else {
      bottom = top + totalH;
    }
  }
  let clusters: Cluster[] = items.map((it) => ({
    items: [it],
    totalH: it.height,
    top: clusterTop([it], top, bottom),
  }));
  // Merge adjacent clusters that overlap (ideal positions too
  // close, or a bound clamp pushed one into the next) until
  // the stack is clean. Merging only ever joins neighbors in
  // price order, so order can never invert.
  for (;;) {
    let merged = false;
    for (let i = 0; i + 1 < clusters.length; i++) {
      const a = clusters[i];
      const b = clusters[i + 1];
      if (!a || !b) continue;
      if (b.top < a.top + a.totalH + GAP - 1e-9) {
        const items2 = [...a.items, ...b.items];
        const totalH2 = a.totalH + GAP + b.totalH;
        clusters = [
          ...clusters.slice(0, i),
          { items: items2, totalH: totalH2, top: clusterTop(items2, top, bottom) },
          ...clusters.slice(i + 2),
        ];
        merged = true;
        break;
      }
    }
    if (!merged) break;
  }
  for (const c of clusters) {
    let y = c.top;
    for (const it of c.items) {
      centers[it.idx] = y + it.height / 2;
      y += it.height + GAP;
    }
  }
}

// Centers aligned with the input order. Ideal centers clamp
// inside the pane first (axisLabelCenterY rule), so an
// off-pane TP/SL still shows at the nearest edge, then
// stacking pushes neighbors off it in price order.
export function stackAxisLabels(
  labels: AxisLabelSpot[],
  paneH: number,
  fixedLabels: FixedAxisLabel[],
): number[] {
  const centers = new Array<number>(labels.length).fill(0);
  const items: Item[] = labels.map((l, idx) => ({
    ...l,
    idx,
    ideal: Math.max(10, Math.min(l.y, Math.max(10, paneH - 10))),
  }));
  // Price order, higher above lower; equal prices keep input
  // order and stack, never pass each other.
  items.sort((a, b) => b.price - a.price || a.idx - b.idx);
  if (fixedLabels.length === 0) {
    stackGroup(items, 0, paneH, false, false, centers);
    return centers;
  }
  // Merge library labels whose boxes overlap or touch into
  // one obstacle (price range + union box), in price order.
  // True y is monotonic in price, so neighbors in price order
  // are neighbors on the axis.
  interface Obstacle {
    priceHi: number;
    priceLo: number;
    top: number;
    bottom: number;
  }
  const obstacles: Obstacle[] = [];
  for (const f of [...fixedLabels].sort((a, b) => b.price - a.price)) {
    const top = f.y - f.height / 2;
    const bottom = f.y + f.height / 2;
    const prev = obstacles[obstacles.length - 1];
    if (prev && top < prev.bottom + GAP) {
      prev.priceLo = f.price;
      prev.top = Math.min(prev.top, top);
      prev.bottom = Math.max(prev.bottom, bottom);
    } else {
      obstacles.push({ priceHi: f.price, priceLo: f.price, top, bottom });
    }
  }
  // Band per item: above every obstacle priced below it,
  // below every obstacle priced at/above its low end. A price
  // inside a merged obstacle's range cannot slot between the
  // flush boxes, so it stacks clear of the union on the side
  // its price rank falls (a demoted SL under the entry lands
  // under the stack, not over the TP; order vs the labels it
  // jumps yields to no-overlap).
  const bands: Item[][] = obstacles.map(() => []);
  bands.push([]);
  for (const it of items) {
    let band = 0;
    while (band < obstacles.length && (obstacles[band]?.priceLo ?? -Infinity) >= it.price)
      band++;
    const inside = obstacles[band];
    if (
      inside &&
      inside.priceLo < it.price &&
      it.price < inside.priceHi &&
      it.price < (inside.priceHi + inside.priceLo) / 2
    )
      band++;
    bands[band]?.push(it);
  }
  bands.forEach((bandItems, band) => {
    const above = band > 0 ? obstacles[band - 1] : undefined;
    const below = band < obstacles.length ? obstacles[band] : undefined;
    stackGroup(
      bandItems,
      above ? above.bottom + GAP : 0,
      below ? below.top - GAP : paneH,
      above !== undefined,
      below !== undefined,
      centers,
    );
  });
  return centers;
}

// Centers the library alignLabels pass will paint these
// labels at (lightweight-charts 4.2 PriceAxisWidget
// _fixLabelOverlap + recalculateOverlapping, replicated):
// edge labels clamp half a box inside, the rest split at
// the pane center and each half stacks away from the
// center, pushing colliding labels flush. The straddling
// pair across the center is never checked, so aligned
// centers can still overlap there; planLibraryLabels below
// is the guard. Input y is the true price coordinate.
export function alignLibraryLabels(
  labels: FixedAxisLabel[],
  paneH: number,
): number[] {
  const centers = labels.map((l) => l.y);
  labels.forEach((l, i) => {
    const half = Math.floor(l.height / 2);
    if (l.y > -half && l.y < half) centers[i] = half;
    if (l.y > paneH - half && l.y < paneH + half) centers[i] = paneH - half;
  });
  const center = paneH / 2;
  const recalculate = (order: number[], direction: 1 | -1) => {
    const first = order[0];
    if (first === undefined) return;
    const initH = labels[first]?.height ?? 0;
    let spaceBefore =
      direction === 1
        ? center - ((centers[first] ?? 0) - initH / 2)
        : (centers[first] ?? 0) - initH / 2 - center;
    spaceBefore = Math.max(0, spaceBefore);
    let groupStart = 0;
    for (let i = 1; i < order.length; i++) {
      const view = order[i];
      const prev = order[i - 1];
      if (view === undefined || prev === undefined) continue;
      const height = labels[prev]?.height ?? 0;
      const coordinate = centers[view] ?? 0;
      const prevFixed = centers[prev] ?? 0;
      const overlap =
        direction === 1
          ? coordinate > prevFixed - height
          : coordinate < prevFixed + height;
      if (overlap) {
        const fixed = prevFixed - height * direction;
        centers[view] = fixed;
        const edge = fixed - (direction * height) / 2;
        const out = direction === 1 ? edge < 0 : edge > paneH;
        if (out && spaceBefore > 0) {
          const desired = direction === 1 ? -1 - edge : edge - paneH;
          const shift = Math.min(desired, spaceBefore);
          for (let k = groupStart; k < order.length; k++) {
            const idx = order[k];
            if (idx !== undefined) centers[idx] = (centers[idx] ?? 0) + direction * shift;
          }
          spaceBefore -= shift;
        }
      } else {
        groupStart = i;
        spaceBefore =
          direction === 1
            ? prevFixed - height - coordinate
            : coordinate - (prevFixed + height);
      }
    }
  };
  const top = labels
    .map((_, i) => i)
    .filter((i) => (labels[i]?.y ?? 0) <= center)
    .sort((a, b) => (labels[b]?.y ?? 0) - (labels[a]?.y ?? 0));
  const bottom = labels
    .map((_, i) => i)
    .filter((i) => (labels[i]?.y ?? 0) > center)
    .sort((a, b) => (labels[a]?.y ?? 0) - (labels[b]?.y ?? 0));
  recalculate(top, 1);
  recalculate(bottom, -1);
  return centers;
}

export interface LibraryLabelSpot extends FixedAxisLabel {
  key: string;
  // Ours can fall back to the painted stack.
  demotable: boolean;
  // Lower is more protected when a pair overlaps: entry
  // over TP/SL/pick over ray.
  priority: number;
}

// Kept library labels with their aligned centers, plus any
// demoted because the library pass left them overlapping
// another label (the pane-center straddle). Demotion
// repeats until the kept set is overlap-free, so the
// painted stack only ever respects honest boxes.
export function planLibraryLabels(
  labels: LibraryLabelSpot[],
  paneH: number,
): {
  kept: (LibraryLabelSpot & { center: number })[];
  demoted: LibraryLabelSpot[];
} {
  let kept = [...labels];
  const demoted: LibraryLabelSpot[] = [];
  for (;;) {
    const centers = alignLibraryLabels(kept, paneH);
    const placed = kept
      .map((l, i) => ({ ...l, center: centers[i] ?? l.y }))
      .sort((a, b) => a.center - b.center || b.price - a.price);
    let victim: LibraryLabelSpot | undefined;
    for (let i = 0; i + 1 < placed.length; i++) {
      const a = placed[i];
      const b = placed[i + 1];
      if (!a || !b) continue;
      if (b.center - b.height / 2 >= a.center + a.height / 2 - 1e-9) continue;
      const candidates = [a, b].filter((l) => l.demotable);
      if (candidates.length === 0) continue;
      victim = candidates.sort(
        (x, y) => y.priority - x.priority || y.center - x.center,
      )[0];
      break;
    }
    if (!victim) {
      return {
        kept: kept.map((l, i) => ({ ...l, center: centers[i] ?? l.y })),
        demoted,
      };
    }
    demoted.push(victim);
    kept = kept.filter((l) => l.key !== victim?.key);
  }
}
