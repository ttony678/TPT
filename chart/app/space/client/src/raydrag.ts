// Ray-body drag geometry (Tony Dec 20 2026, drawing edit
// polish): press the selected white ray itself and drag the
// whole ray, not just its blue anchor dots. Horizontal ray:
// price only, anchor bar/time unchanged (TradingView). Trend
// ray: both anchors translate by the same integer bar shift
// and the same price ratio, so slope/shape are preserved on
// the log scale. The shift moves each anchor's exact time by
// whole bars (Tony Dec 26 2026), preserving any intrabar
// offset from a smaller timeframe; it never rewrites the
// time to the larger timeframe's bar start. Relative from the drag-start anchors every
// move (data-space origin), never absolute to the finger, so
// the ray does not jump to where it was grabbed. The dragged
// price snaps to the OHLC+M level of the candle under the
// pointer within threshold; Shift/Ctrl frees it for a buffer
// off the level. Pure so the geometry unit-tests like
// drawaim.ts / axislabels.ts; App.tsx owns pointer state.

export interface RayAnchor {
  idx: number;
  price: number;
  time: number;
}

export interface RayAnchors {
  a: RayAnchor;
  b?: RayAnchor;
}

// Snap target for a dragged price: the nearest OHLC+M level
// whose y is within threshold px of the dragged anchor's y,
// or null (free price). Levels and their y's are parallel;
// a null y (level off-scale) never snaps.
export function snapRayPrice(
  levelYs: (number | null)[],
  levels: number[],
  priceY: number | null,
  threshold: number,
): number | null {
  if (priceY === null) return null;
  let best: number | null = null;
  let bd = 1e9;
  for (let i = 0; i < levels.length; i++) {
    const ly = levelYs[i];
    const pr = levels[i];
    if (ly === null || ly === undefined || pr === undefined) continue;
    if (Math.abs(ly - priceY) < bd) {
      bd = Math.abs(ly - priceY);
      best = pr;
    }
  }
  return best !== null && bd < threshold ? best : null;
}

export function translateRay(
  type: "h" | "t",
  before: RayAnchors,
  dLogical: number,
  priceRatio: number,
  snapPrice: number | null,
  tfSecs: number,
  barCount: number,
  // Right clamp: last future bar slot when projecting
  // (cursor.ts FUTURE_BARS), so a trend ray can drag into
  // the future; defaults to the last loaded bar.
  maxIdx: number = barCount - 1,
): RayAnchors {
  if (type === "h" || !before.b) {
    return {
      a: {
        idx: before.a.idx,
        price: snapPrice ?? before.a.price * priceRatio,
        time: before.a.time,
      },
    };
  }
  const shift = Math.round(dLogical);
  const clamp = (i: number) => Math.max(0, Math.min(maxIdx, i));
  const ai = clamp(before.a.idx + shift);
  const bi = clamp(before.b.idx + shift);
  const aRaw = before.a.price * priceRatio;
  // Snapping anchor a scales both prices by the same factor,
  // so the b/a ratio (log slope) survives the snap.
  const factor = snapPrice !== null && aRaw > 0 ? snapPrice / aRaw : 1;
  return {
    a: {
      idx: ai,
      price: snapPrice ?? aRaw,
      time: before.a.time + (ai - before.a.idx) * tfSecs,
    },
    b: {
      idx: bi,
      price: before.b.price * priceRatio * factor,
      time: before.b.time + (bi - before.b.idx) * tfSecs,
    },
  };
}

export function anchorsEqual(x: RayAnchors, y: RayAnchors): boolean {
  const eq = (p?: RayAnchor, q?: RayAnchor) =>
    p === q ||
    (!!p && !!q && p.idx === q.idx && p.price === q.price && p.time === q.time);
  return eq(x.a, y.a) && eq(x.b, y.b);
}
