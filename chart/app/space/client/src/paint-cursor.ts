// Cursor and axis label painting (Epic 6.7, PR 4 of 4, moved out
// of App.tsx paint() unchanged): the TP/SL pick cursor, the drawing
// aim cursor with its preview ray, the normal crosshair with its
// date and snap pills, and the price-axis labels. paint() calls them
// in this order where the blocks used to sit: over the setup
// overlay, under the midpoint dots. Cursors only collect their axis
// labels; paintAxisLabels, last, turns everything collected (rays
// and setups too) into library price lines and the painted stack.
// paint() keeps the canvas setup, the pane clip, and deriving the
// cursor position from the sticky anchor.
import type {
  IChartApi,
  IPriceLine,
  ISeriesApi,
  Logical,
} from "lightweight-charts";
import type { api, ApiResponse } from "./api";
import {
  axisLabelBoxWidth,
  axisBoundaryX,
  AXIS_LABEL_BOX_EXTRA,
  AXIS_LABEL_LEFT,
  AXIS_LABEL_TEXT_LEFT,
  planLibraryLabels,
  stackAxisLabels,
} from "./axislabels";
import { dateLabelTop, epochAtBarIdx, snapLabelTop } from "./cursor";
import type { AimCursor, DrawKind } from "./drawaim";
import type { Anchor } from "./drawingstate";
import { candleCountdownText, TF_SECS } from "./live";
import type { RayAxisLabel } from "./paint-rays";
import type { SetupAxisLabel } from "./paint-setups";
import { tpSlPickLabel } from "./pick";

type Candle = ApiResponse<typeof api, "getChart">["dataset"]["data"][number];
type Timeframe = ApiResponse<typeof api, "getChart">["tf"];
type Ctx = CanvasRenderingContext2D;
type Series = ISeriesApi<"Candlestick">;

// One painted axis label. Font size is where the shrink to fit
// the axis starts: default bold 11, plain 12.
export interface PaintedAxisLabel extends SetupAxisLabel {
  // Second line under the price (current-price label's
  // candle-close countdown). dom labels position the DOM
  // box instead of painting on the overlay canvas, so the
  // countdown text updates on its own clock.
  subtext?: string;
  dom?: boolean;
}

export interface PickCursorPaint {
  // Changed: drawn on, and the pick price's axis label pushed.
  readonly ctx: Ctx;
  readonly libLabels: Pick<RayAxisLabel[], "push">;
  readonly axisLabels: Pick<PaintedAxisLabel[], "push">;

  readonly candles: Pick<Series, "priceToCoordinate">;
  // The TP/SL pick; null paints nothing.
  readonly pp: {
    readonly field: "tp" | "sl";
    readonly entryRef: number | null;
    readonly direction: string;
    readonly chosen: boolean;
  } | null;
  // The cursor itself while picking.
  readonly sticky: {
    readonly logical: number;
    readonly price: number;
    readonly snapLabel: string;
    readonly snapPrice: number | null;
  } | null;
  readonly xAtFractionalLogical: (logical: number) => number | null;
  readonly C: Readonly<Record<"candleBear", string>>;
  readonly w: number;
  readonly axisW: number;
  readonly paneH: number;
}

export interface AimCursorPaint {
  // Changed: drawn on, and the aim price's axis label pushed.
  readonly ctx: Ctx;
  readonly axisLabels: Pick<PaintedAxisLabel[], "push">;

  readonly chart: Pick<IChartApi, "timeScale">;
  readonly candles: Pick<Series, "priceToCoordinate">;
  // The drawing being placed; null paints nothing.
  readonly aim: {
    readonly kind: DrawKind;
    readonly cursor: Readonly<AimCursor> | null;
    readonly first: Readonly<Anchor> | null;
  } | null;
  // Only whether an exit ray is being placed (amber, not blue).
  readonly pick: object | null;
  readonly precision: number;
  readonly epochLabel: (epoch: number) => string;
  readonly fmtPrice: (price: number, precision: number) => string;
  readonly xAtFractionalLogical: (logical: number) => number | null;
  readonly C: Readonly<Record<"border", string>>;
  readonly w: number;
  readonly axisW: number;
  readonly paneW: number;
  readonly paneH: number;
}

export interface CrosshairPaint {
  // Changed: drawn on, and the cursor price's axis label pushed.
  readonly ctx: Ctx;
  readonly axisLabels: Pick<PaintedAxisLabel[], "push">;

  readonly candles: Pick<Series, "coordinateToPrice" | "priceToCoordinate">;
  readonly showCursor: boolean;
  readonly cursorX: number | null;
  readonly cursorY: number | null;
  readonly hoverIdx: number | null;
  readonly snapPrice: number | null;
  readonly snapLabel: string;
  readonly rsiExpanded: boolean;
  readonly dataEpochs: readonly number[];
  readonly tf: Timeframe;
  readonly precision: number;
  readonly epochLabel: (epoch: number) => string;
  readonly fmtPrice: (price: number, precision: number) => string;
  readonly C: Readonly<Record<"border", string>>;
  readonly w: number;
  readonly axisW: number;
  readonly paneW: number;
  readonly paneH: number;
}

export interface AxisLabelsPaint {
  // Changed: drawn on (unclipped for the axis, then clipPane
  // re-clips), the current-price and demoted labels pushed, the
  // library price lines and their applied record synced, and the
  // current-price DOM box placed.
  readonly ctx: Ctx;
  readonly clipPane: () => void;
  readonly axisLabels: PaintedAxisLabel[];
  readonly candles: Pick<
    Series,
    "createPriceLine" | "priceToCoordinate" | "removePriceLine"
  >;
  readonly priceLines: Map<
    string,
    { line: IPriceLine; price: number; bg: string; fg: string }
  >;
  readonly lastPriceLabelRef: { readonly current: HTMLElement | null };
  readonly lastPriceTextRef: { readonly current: HTMLElement | null };
  readonly countdownTextRef: { readonly current: HTMLElement | null };

  readonly libLabels: readonly RayAxisLabel[];
  // Only the last bar, for the current-price label.
  readonly data: readonly Pick<Candle, "open" | "close">[];
  readonly tf: Timeframe;
  readonly precision: number;
  readonly fmtPrice: (price: number, precision: number) => string;
  readonly C: Readonly<Record<"candleBull" | "candleBear", string>>;
  readonly w: number;
  readonly axisW: number;
  readonly paneH: number;
}

export function paintPickCursor({
  ctx, libLabels, axisLabels, candles, pp, sticky,
  xAtFractionalLogical, C, w, axisW, paneH,
}: PickCursorPaint): void {
  // TP/SL cursor: dotted line in the field color (TP green
  // profit, SL red loser), always up while picking (centered
  // blank until moved/typed). Left label is TP/SL + percent
  // from entry (one decimal max) + snap letter when snapped
  // (Tony Dec 21 2026, core tpSlPickLabel); the price
  // numeral lives on the right axis label (Tony, Dec 19
  // 2026: keep the price axis label).
  if (pp) {
    const rx = w - axisW;
    const color = pp.field === "tp" ? "#00e676" : "#ff5252";
    const priceLine = (
      price: number,
      label: string,
      alpha: number,
      width: number,
    ) => {
      const y = candles.priceToCoordinate(price);
      if (y === null) return;
      ctx.globalAlpha = alpha;
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.setLineDash([2, 4]);
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(rx, y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.font = "bold 11px system-ui";
      const lt = tpSlPickLabel(
        pp.field,
        price,
        pp.entryRef,
        pp.direction,
        label,
        pp.chosen,
      );
      ctx.fillStyle = "rgba(5,7,10,0.8)";
      ctx.fillRect(5, y - 18, ctx.measureText(lt).width + 6, 15);
      ctx.fillStyle = color;
      ctx.fillText(lt, 8, y - 6);
      // Price axis label (Tony Dec 20 2026, "Apply to Tp
      // sl lines?"): a library price line, price only like
      // the saved TP/SL labels (TP green, SL bearish-red,
      // black text both); the left label above still
      // reads TP/SL + percent + snap letter.
      // The diff sync below moves it with applyOptions as
      // the drag changes the price. Off-pane (snap level
      // outside the visible range) it falls back to the
      // painted label clamped to the nearest edge, stacked
      // against the other axis labels (axislabels.ts) so
      // dragging across entry/last price stacks instead of
      // covering them.
      if (y >= 0 && y <= paneH) {
        libLabels.push({
          key: `pick:${pp.field}`,
          price,
          y,
          bg: pp.field === "tp" ? color : C.candleBear,
          fg: "#05070a",
        });
      } else {
        axisLabels.push({
          price,
          y,
          height: 17,
          bg: pp.field === "tp" ? color : C.candleBear,
          fg: "#05070a",
          text: `${Number(price.toPrecision(8))}`,
          bold: false,
          fontSize: 12,
        });
      }
      ctx.globalAlpha = 1;
    };
    // The cursor renders as the sticky cursor itself:
    // vertical at its logical + horizontal price line, both
    // field color, always up, no preview/ghost beside it.
    if (sticky) {
      // Same fractional-x helper as the normal cursor;
      // pick logicals are integers, so this renders
      // exactly where logicalToCoordinate did.
      const x = xAtFractionalLogical(sticky.logical);
      if (x !== null) {
        ctx.strokeStyle =
          pp.field === "tp" ? "rgba(0,230,118,0.55)" : "rgba(255,82,82,0.55)";
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x, 0);
        ctx.lineTo(x, paneH);
        ctx.stroke();
        ctx.setLineDash([]);
      }
      priceLine(
        sticky.snapPrice ?? sticky.price,
        sticky.snapLabel,
        1,
        2.5,
      );
    }
  }
}

export function paintAimCursor({
  ctx, axisLabels, chart, candles, aim, pick, precision, epochLabel,
  fmtPrice, xAtFractionalLogical, C, w, axisW, paneW, paneH,
}: AimCursorPaint): void {
  // Drawing aim cursor (drawaim.ts): its own cursor, always
  // up while aiming (center-seeded, drag moves it, tap
  // confirms). Crosshair + solid dot at the cursor, preview ray
  // for the would-be drawing (horizontal: from the cursor
  // to the axis; trend anchor 2: through the cursor to the
  // axis, same endpoint as a confirmed Trend Ray), snap
  // pill + axis price label like the normal cursor. Blue
  // (#2962ff, Tony Dec 20 2026: "I meant the cursor when
  // placing the drawings") normally, amber while drawing
  // an exit ray (pick state). The axis label carries the
  // cursor color too; confirmed drawings stay white.
  if (aim?.cursor) {
    const cur = aim.cursor;
    const color = pick ? "#ffb74d" : "#2962ff";
    const cx = xAtFractionalLogical(cur.logical);
    const price = cur.snapPrice ?? cur.price;
    const cy = candles.priceToCoordinate(price);
    const rx = w - axisW;
    if (cx !== null) {
      ctx.strokeStyle = pick
        ? "rgba(255,183,77,0.55)"
        : "rgba(41,98,255,0.55)";
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(cx, 0);
      ctx.lineTo(cx, paneH);
      ctx.stroke();
      ctx.setLineDash([]);
      // Date pill from the snapped bar's start epoch:
      // future slots date the same way (Dec 23 2026).
      {
        const label = epochLabel(cur.time);
        ctx.font = "12px system-ui";
        const lw = ctx.measureText(label).width + 16;
        const lx = Math.max(0, Math.min(cx - lw / 2, paneW - lw));
        const ly = dateLabelTop(paneH);
        ctx.fillStyle = C.border;
        ctx.fillRect(lx, ly, lw, 20);
        ctx.fillStyle = "#fff";
        ctx.fillText(label, lx + 8, ly + 14);
      }
    }
    if (cy !== null) {
      ctx.strokeStyle = pick
        ? "rgba(255,183,77,0.55)"
        : "rgba(41,98,255,0.55)";
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, cy);
      ctx.lineTo(rx, cy);
      ctx.stroke();
      ctx.setLineDash([]);
      axisLabels.push({
        price,
        y: cy,
        height: 17,
        bg: color,
        fg: pick ? "#05070a" : "#ffffff",
        text: fmtPrice(price, precision),
        bold: false,
      });
      if (cur.snapPrice !== null) {
        const snapText = `${cur.snapLabel} ${fmtPrice(cur.snapPrice, precision)}`;
        ctx.font = "12px system-ui";
        const snapTop = snapLabelTop(cy, paneH);
        if (snapTop !== null) {
          const sw = ctx.measureText(snapText).width + 12;
          ctx.fillStyle = "rgba(19,23,34,0.92)";
          ctx.fillRect(4, snapTop, sw, 18);
          ctx.fillStyle = "#fff";
          ctx.fillText(snapText, 10, snapTop + 13);
        }
      }
    }
    // Trend anchor 1 already confirmed: solid dot on it, preview
    // the ray through the aim cursor to the axis.
    if (aim.first) {
      const ax = chart.timeScale().logicalToCoordinate(aim.first.idx as Logical);
      const ay = candles.priceToCoordinate(aim.first.price);
      if (ax !== null && ay !== null) {
        ctx.beginPath();
        ctx.arc(ax, ay, 3, 0, 7);
        ctx.fillStyle = color;
        ctx.fill();
        if (cx !== null && cy !== null) {
          const ey =
            cx === ax ? cy : ay + ((cy - ay) * (rx - ax)) / (cx - ax);
          ctx.beginPath();
          ctx.moveTo(ax, ay);
          ctx.lineTo(rx, ey);
          ctx.strokeStyle = pick
            ? "rgba(255,183,77,0.7)"
            : "rgba(41,98,255,0.6)";
          ctx.lineWidth = 2;
          ctx.stroke();
        }
      }
    }
    // Horizontal preview: the ray as it would confirm,
    // from the cursor to the price axis.
    if (aim.kind === "h" && cx !== null && cy !== null) {
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(rx, cy);
      ctx.strokeStyle = pick
        ? "rgba(255,183,77,0.7)"
        : "rgba(41,98,255,0.6)";
      ctx.lineWidth = 2;
      ctx.stroke();
    }
    if (cx !== null && cy !== null) {
      // Just a solid blue dot, no inner color (amber in
      // exit-ray Draw, like the rest of that cursor).
      ctx.beginPath();
      ctx.arc(cx, cy, 3, 0, 7);
      ctx.fillStyle = color;
      ctx.fill();
    }
  }
}

export function paintCrosshair({
  ctx, axisLabels, candles, showCursor, cursorX, cursorY, hoverIdx,
  snapPrice, snapLabel, rsiExpanded, dataEpochs, tf, precision,
  epochLabel, fmtPrice, C, w, axisW, paneW, paneH,
}: CrosshairPaint): void {
  // Own crosshair: vertical + condensed bar label (hidden
  // while tapping an existing exit ray; TP/SL pick and
  // drawing aim render their own cursors above, generic
  // skipped so a preserved sticky/hover cursor never
  // paints beside the aim cursor)
  if (showCursor && cursorX !== null) {
    ctx.strokeStyle = "rgba(255,255,255,0.35)";
    ctx.setLineDash([4, 4]);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cursorX, 0);
    ctx.lineTo(cursorX, paneH);
    ctx.stroke();
    ctx.setLineDash([]);
    // With the RSI pane expanded the dates live on its
    // time axis (crosshair label there); the main-pane
    // date pill would duplicate them above the pane seam.
    if (hoverIdx !== null && !rsiExpanded) {
      // Date pill floats above the time axis inside the
      // pane (cursor.ts dateLabelTop): in the axis row it
      // half-covered the tick labels at its edges. Label
      // is the snapped bar's start, future bars included
      // (Dec 23 2026 projection).
      const label = epochLabel(
        epochAtBarIdx(dataEpochs, hoverIdx, TF_SECS[tf]),
      );
      ctx.font = "12px system-ui";
      const lw = ctx.measureText(label).width + 16;
      const lx = Math.max(0, Math.min(cursorX - lw / 2, paneW - lw));
      const ly = dateLabelTop(paneH);
      ctx.fillStyle = C.border;
      ctx.fillRect(lx, ly, lw, 20);
      ctx.fillStyle = "#fff";
      ctx.fillText(label, lx + 8, ly + 14);
    }
  }
  // Horizontal crosshair / snap line + axis price label
  // (collected; painted stacked below).
  if (showCursor && snapPrice === null && cursorY !== null) {
    ctx.strokeStyle = "rgba(255,255,255,0.35)";
    ctx.setLineDash([4, 4]);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, cursorY);
    ctx.lineTo(w - axisW, cursorY);
    ctx.stroke();
    ctx.setLineDash([]);
    const cp = candles.coordinateToPrice(cursorY);
    if (cp !== null) {
      axisLabels.push({
        price: cp,
        y: cursorY,
        height: 17,
        bg: C.border,
        fg: "#fff",
        text: fmtPrice(cp, precision),
        bold: false,
      });
    }
  }
  if (showCursor && snapPrice !== null) {
    const sy = candles.priceToCoordinate(snapPrice);
    if (sy !== null) {
      ctx.strokeStyle = "rgba(255,255,255,0.6)";
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, sy);
      ctx.lineTo(w - axisW, sy);
      ctx.stroke();
      ctx.setLineDash([]);
      // Snap label: opaque pill above the line, flipping
      // below it near the top so it never collides with
      // the OHLC readout, hidden when the snap price is
      // off-pane (cursor.ts snapLabelTop). Bare text at
      // sy-4 overlapped OHLC/candles with no background.
      const snapText = `${snapLabel} ${fmtPrice(snapPrice, precision)}`;
      ctx.font = "12px system-ui";
      const snapTop = snapLabelTop(sy, paneH);
      if (snapTop !== null) {
        const sw = ctx.measureText(snapText).width + 12;
        ctx.fillStyle = "rgba(19,23,34,0.92)";
        ctx.fillRect(4, snapTop, sw, 18);
        ctx.fillStyle = "#fff";
        ctx.fillText(snapText, 10, snapTop + 13);
      }
      axisLabels.push({
        price: snapPrice,
        y: sy,
        height: 17,
        bg: C.border,
        fg: "#fff",
        text: fmtPrice(snapPrice, precision),
        bold: false,
      });
    }
  }
}

export function paintAxisLabels({
  ctx, clipPane, axisLabels, candles, priceLines, lastPriceLabelRef,
  lastPriceTextRef, countdownTextRef, libLabels, data, tf, precision,
  fmtPrice, C, w, axisW, paneH,
}: AxisLabelsPaint): void {
  // Library price-line labels sync (Tony Dec 20 2026,
  // "reuse library objects when possible"): horizontal-ray,
  // entry, and TP/SL labels are series price lines with the
  // line hidden, so their design is the current-price
  // label's own (padding, text-hugging shading, rounded
  // corners) and the library aligns them against the last
  // price. Diff against the applied set: create/remove on
  // membership change, applyOptions only when the price or
  // colors actually changed (dragging a ray, TP/SL pick
  // drag), never per tick/frame.
  //
  // Overlap guard (Tony Dec 20 2026: "It's overlapping the
  // entry label"): planLibraryLabels replicates the
  // library align pass over the price lines. Painted
  // labels below stack around the aligned centers (where
  // the boxes really paint), not true price y, and a label
  // the library leaves overlapping another (the
  // pane-center straddle it never checks) demotes to the
  // painted stack for this paint instead of covering the
  // entry. Entry is protected over TP/SL/pick over ray.
  //
  // Current-price label (Tony Dec 20 2026, TV screenshot):
  // two lines inside the price axis, price over the
  // candle-close countdown, in the bull/bear box. It joins
  // the painted stack as a 34px DOM label (the library
  // last-value label is off, single-line only), so it
  // stacks in price order clear of entry/TP/SL/ray and
  // clamps to the nearest pane edge when the price is
  // panned off-scale, countdown always readable. DOM, not
  // canvas, so the countdown text ticks on its own 500ms
  // clock without repainting the overlay.
  const lastBarForLabels = data[data.length - 1];
  const lastYForLabels = lastBarForLabels
    ? candles.priceToCoordinate(lastBarForLabels.close)
    : null;
  if (lastBarForLabels && lastYForLabels !== null) {
    axisLabels.push({
      price: lastBarForLabels.close,
      y: lastYForLabels,
      height: 34,
      bg:
        lastBarForLabels.close >= lastBarForLabels.open
          ? C.candleBull
          : C.candleBear,
      fg: "#fff",
      text: fmtPrice(lastBarForLabels.close, precision),
      bold: false,
      fontSize: 12,
      subtext: candleCountdownText(tf, Date.now()),
      dom: true,
    });
  } else if (lastPriceLabelRef.current) {
    lastPriceLabelRef.current.style.display = "none";
  }
  const labelPlan = planLibraryLabels(
    libLabels.map((l) => ({
      key: l.key,
      price: l.price,
      y: l.y,
      height: 17,
      demotable: true,
      priority: l.key.startsWith("entry:")
        ? 1
        : l.key.startsWith("ray:")
          ? 3
          : 2,
    })),
    paneH,
  );
  const demotedKeys = new Set(labelPlan.demoted.map((l) => l.key));
  for (const l of libLabels) {
    if (!demotedKeys.has(l.key)) continue;
    axisLabels.push({
      price: l.price,
      y: l.y,
      height: 17,
      bg: l.bg,
      fg: l.fg,
      text: fmtPrice(l.price, precision),
      bold: false,
      fontSize: 12,
    });
  }
  const keptLibLabels = libLabels.filter((l) => !demotedKeys.has(l.key));
  {
    const desired = new Map(keptLibLabels.map((l) => [l.key, l]));
    for (const [key, applied] of priceLines) {
      if (!desired.has(key)) {
        candles.removePriceLine(applied.line);
        priceLines.delete(key);
      }
    }
    for (const l of keptLibLabels) {
      const applied = priceLines.get(l.key);
      if (!applied) {
        const line = candles.createPriceLine({
          price: l.price,
          color: l.bg,
          lineVisible: false,
          axisLabelVisible: true,
          axisLabelColor: l.bg,
          axisLabelTextColor: l.fg,
          title: "",
        });
        priceLines.set(l.key, { line, price: l.price, bg: l.bg, fg: l.fg });
      } else if (
        applied.price !== l.price ||
        applied.bg !== l.bg ||
        applied.fg !== l.fg
      ) {
        applied.line.applyOptions({
          price: l.price,
          color: l.bg,
          axisLabelColor: l.bg,
          axisLabelTextColor: l.fg,
        });
        applied.price = l.price;
        applied.bg = l.bg;
        applied.fg = l.fg;
      }
    }
  }

  // Painted axis labels stack (Tony Dec 20 2026, TV): no
  // axis price overlaps another, order is price order, and
  // the kept library price-line labels above are immovable,
  // so ours (cursor/snap, fallbacks, and the two-line
  // current-price DOM box) stack around their aligned
  // boxes (labelPlan centers, where alignLabels actually
  // paints them; library label box is 12px axis font +
  // 2.5px padding top/bottom). Unclip for the axis,
  // re-clip after (pane clip above).
  if (axisLabels.length) {
    const centers = stackAxisLabels(
      axisLabels,
      paneH,
      labelPlan.kept.map((l) => ({
        price: l.price,
        y: l.center,
        height: l.height,
      })),
    );
    ctx.restore();
    axisLabels.forEach((l, i) => {
      const cy = centers[i] ?? l.y;
      // Library label geometry (axislabels.ts constants,
      // PriceAxisViewRenderer at the 12px axis font): the
      // shading hugs the text instead of filling the axis
      // (Tony Dec 20 2026: "padding or margin is off and
      // shading extends further"; Dec 21 screenshot, the
      // current-price box too: text left of TP/entry, box
      // to the axis edge). Box starts exactly on the axis
      // boundary like the library labels (Dec 21 follow-up
      // screenshot: the axis+1 inset left it right of
      // TP/entry), width = widest line + 16, right corners
      // rounded r2, text at axis+10, painted labels keep
      // the 5px tick in the text color at the box's left edge
      // center. Font family is the library default so the
      // text matches the axis.
      let fs = l.fontSize ?? (l.bold ? 11 : 12);
      const font = () =>
        `${l.bold ? "bold " : ""}${fs}px -apple-system, BlinkMacSystemFont, 'Trebuchet MS', Roboto, Ubuntu, sans-serif`;
      ctx.font = font();
      // Font shrinks to fit the measured axis width, from
      // the label's starting size (12 for cursor/snap and
      // the off-pane fallbacks); a long price (many
      // decimals) shrinks instead of spilling off the axis.
      // The two-line current-price box fits its longer line
      // (price or countdown).
      const widest = () =>
        Math.max(
          ctx.measureText(l.text).width,
          l.subtext ? ctx.measureText(l.subtext).width : 0,
        );
      while (
        fs > 8 &&
        widest() + AXIS_LABEL_BOX_EXTRA + AXIS_LABEL_LEFT > axisW
      ) {
        fs -= 1;
        ctx.font = font();
      }
      // Axis boundary in container coords: the library
      // floors its chart width to even, so on odd-width
      // screens its axis (and TP/entry label left edges)
      // sit 1px left of w - axisW (axislabels.ts).
      const axisX = axisBoundaryX(w, axisW);
      if (l.dom) {
        // Current-price box: same geometry as the library
        // TP/entry labels (Tony Dec 21 2026 screenshot:
        // left-align with the other price labels, trim the
        // empty right), price over countdown, no hyphen
        // tick. Box hugs the longer line; text inset is
        // the element's padding-left. Position/color/price
        // set here; countdown text also set here and then
        // kept current by its own clock between paints.
        const el = lastPriceLabelRef.current;
        if (el) {
          el.style.display = "block";
          el.style.left = `${axisX + AXIS_LABEL_LEFT}px`;
          el.style.top = `${cy - l.height / 2}px`;
          el.style.width = `${axisLabelBoxWidth(widest(), axisW)}px`;
          el.style.height = `${l.height}px`;
          el.style.backgroundColor = l.bg;
          el.style.color = l.fg;
          el.style.fontSize = `${fs}px`;
        }
        if (lastPriceTextRef.current)
          lastPriceTextRef.current.textContent = l.text;
        if (countdownTextRef.current && l.subtext)
          countdownTextRef.current.textContent = l.subtext;
        return;
      }
      const boxW =
        Math.ceil(ctx.measureText(l.text).width) + AXIS_LABEL_BOX_EXTRA;
      const top = cy - l.height / 2;
      ctx.fillStyle = l.bg;
      ctx.beginPath();
      if (typeof ctx.roundRect === "function")
        ctx.roundRect(
          axisX + AXIS_LABEL_LEFT,
          top,
          boxW,
          l.height,
          [0, 2, 2, 0],
        );
      else ctx.rect(axisX + AXIS_LABEL_LEFT, top, boxW, l.height);
      ctx.fill();
      ctx.fillStyle = l.fg;
      ctx.fillRect(axisX + AXIS_LABEL_LEFT, cy - 0.5, 5, 1);
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(l.text, axisX + AXIS_LABEL_TEXT_LEFT, cy);
      ctx.textBaseline = "alphabetic";
    });
    clipPane();
  }
}
