// Indicator painting (Epic 6.7, PR 1 of 4, moved out of App.tsx
// paint() unchanged): FVG boxes, computed trends, defended opens,
// and midpoint dots. paint() calls each at the point its block
// used to sit, because the draw order is shared with the rest:
// FVG on the canvas behind the candles, trends and opens under
// the hand rays, midpoints last, over the axis-label pass.
// paint() keeps the canvas setup, the pane clip on the overlay
// canvas, the theme colors, and the painted exit geometry that
// hides coincident trends.
import type { IChartApi, ISeriesApi, Logical } from "lightweight-charts";
import type { api, ApiResponse } from "./api";
import { computedLineCoincidesWithExit, type TptOverlayLine } from "./manage";
import type { MidDot } from "./perf";
import type { Toggles } from "./prefs";

type ChartPayload = ApiResponse<typeof api, "getChart">;
type Dataset = ChartPayload["dataset"];
type Candle = Dataset["data"][number];
type Timeframe = ChartPayload["tf"];

// What every indicator reads. Nothing here is changed; the
// functions only draw on the canvas context they are given.
export interface IndicatorPaintBase {
  readonly chart: Pick<IChartApi, "timeScale">;
  readonly candles: Pick<ISeriesApi<"Candlestick">, "priceToCoordinate">;
  // Exit or TP/SL pick is on: indicators hide.
  readonly limited: boolean;
}

export interface FvgPaint extends IndicatorPaintBase {
  // The canvas behind the candles, not the overlay.
  readonly fctx: CanvasRenderingContext2D;
  readonly ds: Pick<Dataset, "fvg">;
  readonly fvgIdx: readonly { start: number; end: number }[];
  readonly t: Readonly<Pick<Toggles, "fvg" | "fvgInvalidated">>;
  readonly C: Readonly<
    Record<"fvgBull" | "fvgBullMit" | "fvgBear" | "fvgBearMit", string>
  >;
  readonly paneW: number;
  readonly paneH: number;
  // Bar spacing in pixels.
  readonly sp: number;
}

export interface TrendPaint extends IndicatorPaintBase {
  readonly ctx: CanvasRenderingContext2D;
  readonly ds: Pick<Dataset, "lines" | "color">;
  readonly trendIdx: readonly { x1: number; x2: number }[];
  readonly dataEpochs: readonly number[];
  readonly tf: Timeframe;
  readonly t: Readonly<
    Pick<Toggles, "activeTrends" | "brokenTrends" | "invalidatedTrends">
  >;
  readonly C: Readonly<Record<"brokenBull" | "brokenBear", string>>;
  readonly paintedExitLines: readonly TptOverlayLine[];
  readonly w: number;
  readonly axisW: number;
  readonly sp: number;
}

export interface OpenPaint extends IndicatorPaintBase {
  readonly ctx: CanvasRenderingContext2D;
  readonly ds: Pick<Dataset, "opens">;
  readonly openIdx: readonly number[];
  readonly t: Readonly<Pick<Toggles, "opens">>;
  readonly C: Readonly<Record<"openBull" | "openBear", string>>;
  readonly sp: number;
}

export interface MidpointPaint extends IndicatorPaintBase {
  readonly ctx: CanvasRenderingContext2D;
  readonly data: readonly Candle[];
  readonly midDots: readonly MidDot[];
  readonly t: Readonly<Pick<Toggles, "midpoints">>;
  readonly C: Readonly<Record<"midBull" | "midBear", string>>;
}

// FVG behind candles, clipped at price axis
export function paintFvgs({
  fctx, chart, candles, limited, ds, fvgIdx, t, C, paneW, paneH, sp,
}: FvgPaint): void {
  if (!limited) {
  fctx.save();
  fctx.beginPath();
  fctx.rect(0, 0, paneW, paneH);
  fctx.clip();
  for (let fi = 0; fi < ds.fvg.length; fi++) {
    const b = ds.fvg[fi];
    const idx = fvgIdx[fi];
    if (!b || !idx) continue;
    if (b.mitigated ? !t.fvgInvalidated : !t.fvg) continue;
    if (idx.start < 0 || idx.end < 0) continue;
    const x1 = chart.timeScale().logicalToCoordinate(idx.start as Logical);
    const x2 = chart.timeScale().logicalToCoordinate(idx.end as Logical);
    if (x1 === null || x2 === null) continue;
    const y1 = candles.priceToCoordinate(b.hi);
    const y2 = candles.priceToCoordinate(b.lo);
    if (y1 === null || y2 === null) continue;
    fctx.fillStyle = b.bull
      ? b.mitigated
        ? C.fvgBullMit
        : C.fvgBull
      : b.mitigated
        ? C.fvgBearMit
        : C.fvgBear;
    // Unmitigated FVG projects to the price axis (Dec 23
    // 2026 future projection, like the rays/trends): its
    // box end is the live bar, and scrolling right keeps
    // the zone in view so a trend/price meeting it dates
    // off the axis. Mitigated boxes keep their fixed end.
    const boxRight = b.mitigated ? x2 + sp : paneW;
    fctx.fillRect(x1, y1, Math.max(boxRight - x1, 2), y2 - y1);
  }
  fctx.restore();
  }
}

// Computed trend candidates
export function paintTrends({
  ctx, chart, candles, limited, ds, trendIdx, dataEpochs, tf, t, C,
  paintedExitLines, w, axisW, sp,
}: TrendPaint): void {
  for (let li = 0; li < (limited ? 0 : ds.lines.length); li++) {
    const L = ds.lines[li];
    const idx = trendIdx[li];
    if (!L || !idx) continue;
    if (L.broken ? !t.brokenTrends : L.invalidated ? !t.invalidatedTrends : !t.activeTrends)
      continue;
    if (idx.x1 < 0 || idx.x2 < 0) continue;
    // Same line as a painted exit: the exit line carries it.
    if (
      paintedExitLines.some((exitLine) =>
        computedLineCoincidesWithExit(
          { x1: idx.x1, y1: L.y1, x2: idx.x2, y2: L.y2 },
          exitLine,
          dataEpochs,
          tf,
        ),
      )
    )
      continue;
    const x1 = chart.timeScale().logicalToCoordinate(idx.x1 as Logical);
    const x2 = chart.timeScale().logicalToCoordinate(idx.x2 as Logical);
    if (x1 === null || x2 === null) continue;
    const y1 = candles.priceToCoordinate(L.y1);
    const y2 = candles.priceToCoordinate(L.y2);
    if (y1 === null || y2 === null) continue;
    ctx.strokeStyle = L.broken
      ? L.kind === "high"
        ? C.brokenBull
        : C.brokenBear
      : L.invalidated
        ? ds.color.replace("0.9", "0.35")
        : ds.color;
    ctx.setLineDash(L.invalidated ? [6, 5] : []);
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    const rightEdge = L.broken || L.invalidated ? x2 : w - axisW;
    const barsBeyond = sp ? (rightEdge - x2) / sp : 0;
    const yEdge = candles.priceToCoordinate(L.y2 * Math.exp(L.slope * barsBeyond));
    ctx.lineTo(rightEdge, yEdge === null ? y2 : yEdge);
    ctx.stroke();
  }
  ctx.setLineDash([]);
}

// Defended opens
export function paintOpens({
  ctx, chart, candles, limited, ds, openIdx, t, C, sp,
}: OpenPaint): void {
  if (t.opens && !limited) {
    for (let oi = 0; oi < ds.opens.length; oi++) {
      const o = ds.opens[oi];
      if (!o) continue;
      const idx = openIdx[oi] ?? -1;
      if (idx < 0) continue;
      const x1 = chart.timeScale().logicalToCoordinate(idx as Logical);
      const y = candles.priceToCoordinate(o.price);
      if (x1 === null || y === null) continue;
      ctx.strokeStyle = o.bull ? C.openBull : C.openBear;
      ctx.lineWidth = 4;
      ctx.beginPath();
      ctx.moveTo(x1 - sp * 0.395, y);
      ctx.lineTo(x1 + sp * 0.395, y);
      ctx.stroke();
    }
  }
}

// Midpoint dots: arithmetic (open+close)/2 mapped through log scale,
// defended only, body >= 6px. (ADR 2, 5) Defended check excludes
// the live candle: only a closed candle past the midpoint
// undefends it (core v11).
export function paintMidpoints({
  ctx, chart, candles, limited, data, midDots, t, C,
}: MidpointPaint): void {
  if (!t.midpoints || limited) return;
  // Dots precomputed per dataset (perf.ts computeMidDots,
  // O(n) suffix scan); only the live candle's dot is per
  // paint, it ticks every second and is always defended.
  const liveBar = data[data.length - 1];
  const dots = liveBar
    ? [
        ...midDots,
        {
          i: data.length - 1,
          mid: (liveBar.open + liveBar.close) / 2,
          bull: liveBar.close >= liveBar.open,
          hi: Math.max(liveBar.open, liveBar.close),
          lo: Math.min(liveBar.open, liveBar.close),
        },
      ]
    : midDots;
  for (const dot of dots) {
    const x = chart.timeScale().logicalToCoordinate(dot.i as Logical);
    if (x === null) continue;
    const yTop = candles.priceToCoordinate(dot.hi);
    const yBot = candles.priceToCoordinate(dot.lo);
    if (yTop === null || yBot === null || yBot - yTop < 6) continue;
    const yMid = candles.priceToCoordinate(dot.mid);
    if (yMid === null) continue;
    // Plain dot in the chosen midpoint color, no ring (core, Dec 18 2026).
    ctx.beginPath();
    ctx.arc(x, yMid, 2.5, 0, 7);
    ctx.fillStyle = dot.bull ? C.midBull : C.midBear;
    ctx.fill();
  }
}
