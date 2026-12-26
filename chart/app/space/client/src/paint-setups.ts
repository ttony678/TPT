// Setup overlay painting (Epic 6.7, PR 3 of 4, moved out of
// App.tsx paint() unchanged): chart-local setups and the imported
// TPT overlay, each with its entry ray, TP/SL and exit lines,
// Wait/Expired/Exit pills, axis price labels, and the STALE pill.
// paint() calls it at the point the block used to sit: over the
// hand rays, under the TP/SL pick cursor. paint() keeps the
// canvas setup and pane clip, resolves the imported rows and the
// painted exit geometry earlier (computed trends need both), and
// paints the axis labels collected here. The hand ray under a
// setup is in paint-rays.ts.
import type { IChartApi, ISeriesApi } from "lightweight-charts";
import type { api, ApiResponse } from "./api";
import type { LocalDrawing } from "./drawingstate";
import { FUTURE_BARS } from "./cursor";
import {
  entryAnchorEpoch,
  entryStartX,
  epochLogical,
  isDuplicateLocalSetup,
  setupBadgeX,
  timeframeSeconds,
  type TptOverlayLine,
  type TptSetupOverlay,
} from "./manage";
import type { RayAxisLabel } from "./paint-rays";
import { anchorLogicalIdx, fractionalIdx } from "./perf";
import type { Toggles } from "./prefs";
import { expiryMs } from "./setupform.js";
import type { TptSetup } from "./tpttypes";

type Candle = ApiResponse<typeof api, "getChart">["dataset"]["data"][number];
type Timeframe = ApiResponse<typeof api, "getChart">["tf"];
type Setup = ApiResponse<typeof api, "listSetups">["setups"][number];

// One painted axis label: the fallback for a position price
// that is off the visible scale.
export interface SetupAxisLabel {
  price: number;
  y: number;
  height: number;
  bg: string;
  fg: string;
  text: string;
  bold: boolean;
  fontSize?: number;
}

export interface SetupPaint {
  // Changed: drawn on, and axis labels pushed (library price
  // lines, painted fallbacks). Everything below is only read.
  readonly ctx: CanvasRenderingContext2D;
  readonly libLabels: Pick<RayAxisLabel[], "push">;
  readonly axisLabels: Pick<SetupAxisLabel[], "push">;

  readonly chart: Pick<IChartApi, "timeScale">;
  readonly candles: Pick<ISeriesApi<"Candlestick">, "priceToCoordinate">;
  // App.tsx's bar slot <-> pixel helpers, fractions included.
  readonly fractionalLogicalAt: (x: number) => number | null;
  readonly xAtFractionalLogical: (logical: number) => number | null;
  // Exit or TP/SL pick is on: the overlay hides.
  readonly limited: boolean;
  // Only the last close, for the P&L / qty toggle.
  readonly data: readonly Pick<Candle, "close">[];
  // Mutable array type only because fractionalIdx takes one.
  readonly dataEpochs: number[];
  readonly tf: Timeframe;
  readonly drawings: readonly LocalDrawing[];
  readonly setups: readonly Pick<
    Setup,
    | "id" | "drawingId" | "status" | "direction" | "trigger" | "tf"
    | "tp" | "sl" | "entryPrice" | "entryTime" | "exitDrawingId"
    | "exitPrice" | "instrument" | "size" | "margin" | "leverage"
    | "maxWait" | "createdAt"
  >[];
  // TPT rows for this ticker; empty when there is no link.
  readonly imported: readonly (Pick<TptSetup, "id" | "expiresAt"> & {
    readonly overlay: TptSetupOverlay;
  })[];
  readonly tptStale: boolean;
  readonly t: Readonly<Pick<Toggles, "positions" | "pnlQty">>;
  readonly C: Readonly<Record<"setupExit" | "candleBear", string>>;
  readonly w: number;
  readonly axisW: number;
  readonly paneH: number;
  // Bar spacing in pixels.
  readonly sp: number;
}

export function fmtExpiryShort(ms: number): string {
  return new Date(ms).toLocaleDateString("en-US", {
    timeZone: "America/Los_Angeles",
    month: "short",
    day: "numeric",
  });
}

export function paintSetups({
  ctx, libLabels, axisLabels, chart, candles, fractionalLogicalAt,
  xAtFractionalLogical, limited, data, dataEpochs, tf, drawings,
  setups, imported, tptStale, t, C, w, axisW, paneH, sp,
}: SetupPaint): void {
  // Setup overlay (core drawSetups): geometry derives from the
  // drawing itself, so reanchoring updates watching/live/exit.
  if (!limited) {
    const rx = w - axisW;
    const linePoints = (
      d: LocalDrawing,
      factor = 1,
    ): [number, number, number, number] | null => {
      if (d.type === "h" || !d.b) {
        const y = candles.priceToCoordinate(d.a.price * factor);
        if (y === null) return null;
        const x = xAtFractionalLogical(d.a.idx);
        return [x === null ? 0 : x, y, rx, y];
      }
      const x1 = xAtFractionalLogical(d.a.idx);
      const y1 = candles.priceToCoordinate(d.a.price * factor);
      const x2 = xAtFractionalLogical(d.b.idx);
      const y2 = candles.priceToCoordinate(d.b.price * factor);
      if (x1 === null || y1 === null || x2 === null || y2 === null) return null;
      const slope =
        (Math.log(d.b.price) - Math.log(d.a.price)) / (d.b.idx - d.a.idx || 1);
      const yEdge = candles.priceToCoordinate(
        d.b.price * factor * Math.exp((slope * (rx - x2)) / Math.max(1, sp)),
      );
      return [x1, y1, rx, yEdge === null ? y2 : yEdge];
    };
    const badgeRects: { x: number; y: number; w: number }[] = [];
    // x is the point the pill's right edge sticks to
    // (Tony Dec 22 2026: the setup's initial anchor, not
    // the price axis); setupBadgeX clamps inside the plot,
    // pressing right toward the price axis when too few
    // bars sit left of the anchor, never overflowing it.
    const badge = (
      text: string,
      x: number,
      y: number,
      color: string,
      outline?: string,
    ) => {
      ctx.font = "bold 11px system-ui";
      const bw = ctx.measureText(text).width + 14;
      const bx = setupBadgeX(x, bw, rx);
      drawBadge(text, bx, y, bw, color, outline);
    };
    const drawBadge = (
      text: string,
      bx: number,
      y: number,
      bw: number,
      color: string,
      outline?: string,
    ) => {
      let by = Math.max(2, Math.min(y - 9, paneH - 20));
      // Stack badges that would overlap (WATCHING over EXIT).
      for (let guard = 0; guard < 6; guard++) {
        const hit = badgeRects.find(
          (r) => bx < r.x + r.w && bx + bw > r.x && by < r.y + 18 && by + 18 > r.y,
        );
        if (!hit) break;
        by = Math.max(2, hit.y - 20);
      }
      badgeRects.push({ x: bx, y: by, w: bw });
      ctx.fillStyle = color;
      ctx.beginPath();
      if (typeof ctx.roundRect === "function") ctx.roundRect(bx, by, bw, 18, 9);
      else ctx.rect(bx, by, bw, 18);
      ctx.fill();
      // Waiting pills carry direction in the fill and
      // matching outline (Tony Dec 22 2026 alternative):
      // red short, green long; the ray stays white, and
      // the text drops the long/short word.
      if (outline) {
        ctx.strokeStyle = outline;
        ctx.lineWidth = 2;
        ctx.stroke();
      }
      ctx.fillStyle = "#05070a";
      ctx.fillText(text, bx + 7, by + 13);
    };
    // Exit badge at the exit line's initial anchor (Tony
    // Dec 21 2026), centered on it; when the anchor is out
    // of view the badge clamps to the visible edge and its
    // y follows the line at the clamped center.
    const exitBadge = (
      text: string,
      pts: [number, number, number, number],
      color: string,
    ) => {
      ctx.font = "bold 11px system-ui";
      const bw = ctx.measureText(text).width + 14;
      const bx = Math.max(4, Math.min(pts[0] - bw / 2, rx - bw - 2));
      const cx = bx + bw / 2;
      const dx = pts[2] - pts[0];
      const y = dx ? pts[1] + ((cx - pts[0]) * (pts[3] - pts[1])) / dx : pts[1];
      drawBadge(text, bx, y, bw, color);
    };
    const drawingById = new Map(drawings.map((x) => [x.id, x]));
    // Exit line style (Tony Dec 20-21 2026): solid gunmetal,
    // no dashes and no dark casing/halo (Tony Dec 21 2026:
    // "remove the black outline on the line"). Dashes over
    // the duplicate computed/hand line read muddy even
    // lengthened; with computed duplicates suppressed, one
    // solid line is the distinct read: diagonal gunmetal =
    // exit, horizontal green/red = entry, dashed horizontal
    // = TP/SL, thin gray = computed trend, white = hand ray.
    const strokeExitLine = (
      x1: number,
      y1: number,
      x2: number,
      y2: number,
    ) => {
      ctx.strokeStyle = C.setupExit;
      ctx.lineWidth = 2.5;
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
    };
    // Waiting ray (Tony Dec 22 2026): looks like a normal
    // horizontal ray, one thin white stroke at the hand
    // ray's own 1.5 width, no outline, shading, or glow
    // (the earlier 3px outer stroke read too thick);
    // direction lives in the Wait pill fill. The ray
    // starts at its anchor and extends right only, never
    // back to the left edge. Horizontal and trend alike;
    // local setups and the TPT overlay both paint here.
    const strokeWaitingRay = (
      x1: number,
      y1: number,
      x2: number,
      y2: number,
    ) => {
      ctx.setLineDash([]);
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
    };
    // Imported TPT setups for this ticker (ADR-0029,
    // resolved above for exit-duplicate suppression): the
    // setup file is truth, painted automatically from the
    // mirror geometry. A hand-saved exact copy of the same
    // setup (live or watching) is suppressed in the local
    // loop below.
    for (const su of setups) {
      const d = drawingById.get(su.drawingId);
      if (!d) continue;
      const live = su.status === "live";
      if (
        isDuplicateLocalSetup(
          { ...su, drawingPrice: d.type === "h" ? d.a.price : null },
          imported,
        )
      )
        continue;
      if (live && !t.positions) continue;
      const dirColor = su.direction === "long" ? "#00e676" : "#ff5252";
      const pts = linePoints(d);
      if (!pts) continue;
      const expired =
        !live && Date.now() > expiryMs(su.createdAt, su.maxWait, su.tf);
      if (!live) {
        // Thin white ray like a normal hand ray, no
        // outline/shading/glow (strokeWaitingRay). Expired
        // paints nothing here: the plain white hand ray
        // underneath stays, with the gray Expired pill.
        if (!expired) strokeWaitingRay(pts[0], pts[1], pts[2], pts[3]);
        if (su.trigger === "line_limit") {
          const twin = linePoints(d, su.direction === "long" ? 1.003 : 0.997);
          if (twin) {
            ctx.strokeStyle = "rgba(255,255,255,0.55)";
            ctx.lineWidth = 1;
            ctx.setLineDash([2, 4]);
            ctx.beginPath();
            ctx.moveTo(twin[0], twin[1]);
            ctx.lineTo(twin[2], twin[3]);
            ctx.stroke();
            ctx.setLineDash([]);
          }
        }
      }
      let startX = entryStartX(pts[0], rx);
      if (live && su.entryPrice) {
        // Entry ray anchored at its candle (Tony Dec 22
        // 2026, LTC): exact fill time paints inside its bar
        // (fractional index), closest on 30m, never snapped
        // to a bar start; a live copy with no fill time
        // recorded starts at its drawing's initial anchor
        // candle instead of the pane's left edge. TP/SL and
        // a price exit below start at the same startX.
        const anchorEpoch = entryAnchorEpoch({
          entryTime: su.entryTime,
          fallbackEpoch: d.a.time,
        });
        const fx =
          su.entryTime && anchorEpoch === su.entryTime
            ? // logicalToCoordinate returns 0 for fractional
              // logicals; the fractional-x helper interpolates.
              xAtFractionalLogical(
                fractionalIdx(dataEpochs, su.entryTime),
              )
            : pts[0];
        const ey = candles.priceToCoordinate(su.entryPrice);
        if (fx !== null && ey !== null) {
          startX = entryStartX(fx, rx);
          ctx.strokeStyle = dirColor;
          ctx.lineWidth = 2;
          ctx.setLineDash([]);
          ctx.beginPath();
          ctx.moveTo(startX, ey);
          ctx.lineTo(rx, ey);
          ctx.stroke();
          // No anchor/fill dot (Tony Dec 20 2026: "The
          // anchor dot is huge. I don't want any dot"):
          // the ray just starts at the exact fill point,
          // like a plain horizontal ray drawing.
        }
        if (ey !== null) {
          // Entry price on the price axis only (Tony Dec 20
          // 2026): just the price at the entry level on the
          // right axis, no "ENTRY" word and no in-chart label
          // beside the fill point. A library price line, blue
          // background (#2962ff, the app blue) white text, so
          // the label design is the current-price label's own
          // (Tony Dec 20 2026: "match the label design on the
          // current price... Reuse library objects when
          // possible"). Shows even when the fill point is
          // scrolled off-pane horizontally. Vertically
          // off-pane (axis zoomed past the entry) the library
          // label would paint off-canvas, so fall back to the
          // painted label clamped to the nearest edge, same
          // box geometry, stacked like the others
          // (axislabels.ts): a position price stays readable.
          if (ey >= 0 && ey <= paneH) {
            libLabels.push({
              key: `entry:${su.id}`,
              price: su.entryPrice,
              y: ey,
              bg: "#2962ff",
              fg: "#ffffff",
            });
          } else {
            axisLabels.push({
              price: su.entryPrice,
              y: ey,
              height: 17,
              bg: "#2962ff",
              fg: "#fff",
              text: `${Number(su.entryPrice.toPrecision(8))}`,
              bold: false,
              fontSize: 12,
            });
          }
        }
      }
      // TP always green (profit), SL always red (loser),
      // whatever the position direction. Axis label colors
      // ride along: TP green with black text, SL candle_bear
      // red background with black text to match TP (Tony
      // Dec 20 2026: SL briefly copied the bearish current
      // price's white text, then "switch back sl to black
      // text to match tp"; the bearish-red background
      // stays). The SL line itself keeps its #ff5252 field
      // color.
      for (const [price, label, color, labelBg, labelFg] of [
        [su.tp, "TP", "#00e676", "#00e676", "#05070a"],
        [su.sl, "SL", "#ff5252", C.candleBear, "#05070a"],
      ] as [number | null, string, string, string, string][]) {
        if (!price) continue;
        const y = candles.priceToCoordinate(price);
        if (y === null) continue;
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.5;
        // Live line dashes longer (Tony Dec 20 2026): the
        // active TP/SL reads as a dashed line, not dots.
        ctx.setLineDash(live ? [9, 6] : [2, 4]);
        ctx.beginPath();
        ctx.moveTo(startX, y);
        ctx.lineTo(rx, y);
        ctx.stroke();
        ctx.setLineDash([]);
        // TP/SL price on the price axis only (Tony Dec 20
        // 2026: live first, then "Apply to Tp sl lines?"):
        // a library price line, TP green and SL bearish-red,
        // black text both, price only, no
        // "TP"/"SL" word and no
        // duplicate label inside the chart (the watching
        // in-chart label at the line start is gone). The
        // design is the current-price label's own and the
        // library aligns it against last price / entry /
        // rays. Vertically off-pane the library label would
        // paint off-canvas: live falls back to the painted
        // label clamped to the nearest edge, stacked like
        // the others (axislabels.ts), so a position price
        // stays readable; watching shows none off-pane,
        // like a horizontal ray.
        if (y >= 0 && y <= paneH) {
          libLabels.push({
            key: `${label.toLowerCase()}:${su.id}`,
            price,
            y,
            bg: labelBg,
            fg: labelFg,
          });
        } else if (live) {
          axisLabels.push({
            price,
            y,
            height: 17,
            bg: labelBg,
            fg: labelFg,
            text: `${Number(price.toPrecision(8))}`,
            bold: false,
            fontSize: 12,
          });
        }
      }
      const exitD = su.exitDrawingId
        ? drawingById.get(su.exitDrawingId)
        : undefined;
      if (exitD) {
        const ep = linePoints(exitD);
        if (ep) {
          strokeExitLine(ep[0], ep[1], ep[2], ep[3]);
          // Condensed exit badge (Tony Dec 20 2026): C- =
          // close under the line (long exit), C+ = close
          // over it (short exit).
          exitBadge(
            `Exit ${su.direction === "long" ? "C-" : "C+"}`,
            ep,
            C.setupExit,
          );
        }
      } else if (su.exitPrice) {
        const y = candles.priceToCoordinate(su.exitPrice);
        if (y !== null) {
          strokeExitLine(startX, y, rx, y);
          exitBadge(
            `Exit ${su.direction === "long" ? "C-" : "C+"} ${Number(su.exitPrice.toPrecision(8))}`,
            [startX, y, rx, y],
            C.setupExit,
          );
        }
      }
      // No LIVE LONG/SHORT badge (Tony Dec 20 2026): the
      // green (long) / red (short) entry ray itself means
      // live, and it paints only while the setup is live,
      // so closing the position (clearing the entry or
      // deleting the line) takes the ray away with it.
      // Watching/expired keep their badge; the explicit
      // P&L / qty toggle still shows its numbers alone.
      // Short pill (Tony Dec 22 2026): "Wait C- 4h · exp ..."
      // (C- close under = short trigger, C+ close over =
      // long); no long/short word, direction-color fill
      // and matching outline (red short, green long; gray
      // when expired), white-filled/white-outline ray.
      const parts: string[] = [];
      if (!live)
        parts.push(
          `${expired ? "Expired" : "Wait"} ${su.direction === "long" ? "C+" : "C-"} ${su.tf}`,
          `exp ${fmtExpiryShort(expiryMs(su.createdAt, su.maxWait, su.tf))}`,
        );
      // Emotional control: P&L and quantity hidden by default;
      // only the explicit P&L / qty toggle adds them.
      if (t.pnlQty) {
        parts.push(
          su.instrument === "futures"
            ? `${su.margin} USDT x${su.leverage}`
            : `qty ${su.size}`,
        );
        const last = data[data.length - 1];
        if (live && su.entryPrice && last) {
          const pnl =
            (last.close / su.entryPrice - 1) *
            100 *
            (su.direction === "long" ? 1 : -1);
          parts.push(`${pnl >= 0 ? "+" : ""}${pnl.toFixed(2)}%`);
        }
      }
      if (parts.length)
        badge(
          parts.join(" · "),
          pts[0],
          pts[1],
          live ? dirColor : expired ? "#b0bec5" : dirColor,
          live ? undefined : expired ? "#b0bec5" : dirColor,
        );
    }
    // Imported TPT overlay (ADR-0029): same visuals as the
    // chart-local setup overlay above, geometry from the
    // setup file via the mirror. Anchors paint by epoch and
    // extrapolate outside the loaded window; the live entry
    // ray anchors at its candle (Tony Dec 22 2026, LTC):
    // exact fill time when the mirror carries one, else
    // the entry line's initial anchor candle, else the
    // matching local ray's anchor, with TP/SL and a price
    // exit starting at the same x. Setup files store no
    // fill timestamp today, so LTC anchors at its entry
    // line's Dec 5 anchor candle; no fill point is
    // invented from order-check/created times. No size/P&L
    // exists in the geometry, so none can paint.
    const rightLogical = fractionalLogicalAt(rx);
    // Trend anchors paint at the center of the candle bar
    // whose start swallows the anchor time (containing
    // bar, Tony Dec 26 2026), same as hand rays
    // (anchorLogicalIdx): a 30m anchor at :30 inside a 1h
    // bar sits on that 1h candle's wick, never half a bar
    // right at its exact intrabar time. Slope is per
    // containing bar, so an overlay line coincides with
    // the hand ray drawn on the same anchors.
    const overlayLinePoints = (
      line: TptOverlayLine,
      factor = 1,
    ): [number, number, number, number] | null => {
      if (rightLogical === null || dataEpochs.length === 0) return null;
      const maxIdx = dataEpochs.length - 1 + FUTURE_BARS;
      const aIdx = anchorLogicalIdx(
        dataEpochs,
        line.a.time,
        timeframeSeconds(tf),
        maxIdx,
      );
      const bIdx = anchorLogicalIdx(
        dataEpochs,
        line.b.time,
        timeframeSeconds(tf),
        maxIdx,
      );
      const x1 = xAtFractionalLogical(aIdx);
      const y1 = candles.priceToCoordinate(line.a.price * factor);
      const slope =
        bIdx === aIdx
          ? 0
          : (Math.log(line.b.price) - Math.log(line.a.price)) /
            (bIdx - aIdx);
      const y2 = candles.priceToCoordinate(
        line.a.price * factor * Math.exp(slope * (rightLogical - aIdx)),
      );
      if (x1 === null || y1 === null || y2 === null) return null;
      return [x1, y1, rx, y2];
    };
    const overlayAxisLabel = (
      key: string,
      price: number,
      bg: string,
      fg: string,
      fallback: boolean,
    ) => {
      const y = candles.priceToCoordinate(price);
      if (y === null) return;
      if (y >= 0 && y <= paneH) {
        libLabels.push({ key, price, y, bg, fg });
      } else if (fallback) {
        axisLabels.push({
          price,
          y,
          height: 17,
          bg,
          fg,
          text: `${Number(price.toPrecision(8))}`,
          bold: false,
          fontSize: 12,
        });
      }
    };
    for (const row of imported) {
      const ov = row.overlay;
      const live = ov.state === "live";
      if (live && !t.positions) continue;
      const dirColor = ov.direction === "long" ? "#00e676" : "#ff5252";
      let startX = 0;
      // Badge sticks to the entry line's initial anchor
      // (Tony Dec 22 2026, same as local setups); a
      // price-only entry has no anchor, so it keeps the
      // price-axis edge (badgeX stays rx).
      let badgeX = rx;
      let badgeY: number | null = null;
      if (live) {
        if (ov.entryPrice) {
          const y = candles.priceToCoordinate(ov.entryPrice);
          // Anchor candle for the entry ray + TP/SL + price
          // exit (entryAnchorEpoch): fill time when known,
          // else entry-line initial anchor, else the
          // matching local horizontal ray's anchor (the
          // price-only case, same ray the waiting paint
          // uses). No anchor data at all keeps the
          // left-edge span rather than inventing a fill.
          const anchorRay = drawings.find(
            (d) => d.type === "h" && d.a.price === ov.entryPrice,
          );
          const anchorEpoch = entryAnchorEpoch({
            entryTime: ov.entryTime,
            entryLine: ov.entryLine,
            fallbackEpoch: anchorRay?.a.time,
          });
          // Exact fill time paints inside its bar
          // (fractional, like local setups); a drawing
          // anchor paints at its containing bar's center.
          const anchorLogical =
            anchorEpoch === null
              ? null
              : ov.entryTime && anchorEpoch === ov.entryTime
                ? epochLogical(dataEpochs, anchorEpoch, tf)
                : anchorLogicalIdx(
                    dataEpochs,
                    anchorEpoch,
                    timeframeSeconds(tf),
                    dataEpochs.length - 1 + FUTURE_BARS,
                  );
          startX = entryStartX(
            anchorLogical === null
              ? null
              : xAtFractionalLogical(anchorLogical),
            rx,
          );
          if (y !== null) {
            ctx.strokeStyle = dirColor;
            ctx.lineWidth = 2;
            ctx.setLineDash([]);
            ctx.beginPath();
            ctx.moveTo(startX, y);
            ctx.lineTo(rx, y);
            ctx.stroke();
            badgeY = y;
          }
          overlayAxisLabel(
            `tpt-entry:${row.id}`,
            ov.entryPrice,
            "#2962ff",
            "#ffffff",
            true,
          );
        }
      } else {
        const pts = ov.entryLine ? overlayLinePoints(ov.entryLine) : null;
        if (pts) {
          // Thin white ray like a normal hand ray, no
          // outline/shading/glow (same as local setups).
          strokeWaitingRay(pts[0], pts[1], pts[2], pts[3]);
          startX = Math.max(0, Math.min(pts[0], rx));
          badgeX = pts[0];
          badgeY = pts[1];
          if (
            ov.entryKind === "line_limit" &&
            ov.entryLine &&
            ov.lineLimitBufferPct
          ) {
            const factor =
              ov.direction === "long"
                ? 1 + ov.lineLimitBufferPct / 100
                : 1 - ov.lineLimitBufferPct / 100;
            const twin = overlayLinePoints(ov.entryLine, factor);
            if (twin) {
              ctx.strokeStyle = "rgba(255,255,255,0.55)";
              ctx.lineWidth = 1;
              ctx.setLineDash([2, 4]);
              ctx.beginPath();
              ctx.moveTo(twin[0], twin[1]);
              ctx.lineTo(twin[2], twin[3]);
              ctx.stroke();
              ctx.setLineDash([]);
            }
          }
        } else if (ov.entryPrice) {
          const y = candles.priceToCoordinate(ov.entryPrice);
          if (y !== null) {
            // Price-only entry (XRP short: trigger_price,
            // no entryLine in the overlay geometry): the
            // anchor Tony sees is the matching local
            // horizontal ray at the entry price (the
            // duplicate-suppressed copy's drawing). The
            // waiting ray starts at that anchor and
            // extends right only (Tony Dec 22 2026: "is
            // there a reason the line is extended so far
            // back? Keep it a horizontal ray"), and the
            // pill sticks to the same anchor. TP/SL/exit
            // start there too, like the entry-line case.
            // No matching ray = no anchor exists, so the
            // ray spans from the left edge and the pill
            // keeps the price-axis edge.
            const anchorRay = drawings.find(
              (d) => d.type === "h" && d.a.price === ov.entryPrice,
            );
            const ax = anchorRay
              ? xAtFractionalLogical(anchorRay.a.idx)
              : null;
            // Thin white ray like a normal hand ray, no
            // outline/shading/glow, same as entry lines.
            strokeWaitingRay(ax ?? 0, y, rx, y);
            badgeY = y;
            if (ax !== null) {
              badgeX = ax;
              startX = Math.max(0, Math.min(ax, rx));
            }
          }
        }
      }
      for (const [price, label, color, labelBg] of [
        [ov.tp, "TP", "#00e676", "#00e676"],
        [ov.sl, "SL", "#ff5252", C.candleBear],
      ] as [number | null, string, string, string][]) {
        if (!price) continue;
        const y = candles.priceToCoordinate(price);
        if (y === null) continue;
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.5;
        ctx.setLineDash(live ? [9, 6] : [2, 4]);
        ctx.beginPath();
        ctx.moveTo(startX, y);
        ctx.lineTo(rx, y);
        ctx.stroke();
        ctx.setLineDash([]);
        overlayAxisLabel(
          `tpt-${label.toLowerCase()}:${row.id}`,
          price,
          labelBg,
          "#05070a",
          live,
        );
      }
      if (ov.exitLine) {
        const ep = overlayLinePoints(ov.exitLine);
        if (ep) {
          strokeExitLine(ep[0], ep[1], ep[2], ep[3]);
          exitBadge(
            `Exit ${ov.direction === "long" ? "C-" : "C+"}`,
            ep,
            C.setupExit,
          );
        }
      } else if (ov.exitPrice) {
        const y = candles.priceToCoordinate(ov.exitPrice);
        if (y !== null) {
          strokeExitLine(startX, y, rx, y);
          exitBadge(
            `Exit ${ov.direction === "long" ? "C-" : "C+"} ${Number(ov.exitPrice.toPrecision(8))}`,
            [startX, y, rx, y],
            C.setupExit,
          );
        }
      }
      if (!live && badgeY !== null) {
        // Same short pill as local setups (Tony Dec 22
        // 2026): "Wait C- 4h · exp ...", direction-color
        // fill and matching outline (red short, green
        // long), no long/short word; ray stays white.
        const parts = [
          `${ov.status === "trigger_retry" ? "Retry" : "Wait"} ${ov.direction === "long" ? "C+" : "C-"}${ov.timeframe ? ` ${ov.timeframe}` : ""}`,
        ];
        const expMs = row.expiresAt ? Date.parse(row.expiresAt) : Number.NaN;
        if (!Number.isNaN(expMs)) parts.push(`exp ${fmtExpiryShort(expMs)}`);
        badge(parts.join(" · "), badgeX, badgeY, dirColor, dirColor);
      }
    }
    // Stale mirror labels itself on the chart (ADR-0029),
    // not only in Manage: the overlay above may be old, and
    // the auto-sync effect has already asked for a refresh.
    if (tptStale) badge("STALE", rx, 18, "#ff5252");
  }
}
