// Hand-drawn ray painting (Epic 6.7, PR 2 of 4, moved out of
// App.tsx paint() unchanged): horizontal and trend rays, their
// selected and exit-pick states, anchor dots, and the horizontal
// rays' axis price labels. paint() calls it at the point the block
// used to sit: over the computed trends and opens, under the setup
// overlay. The ray being placed (drawing aim) is not here, it
// paints with the cursor in paint(); setup lines and pills paint
// in the setup overlay. paint() keeps the canvas setup and pane
// clip, and turns libLabels into the library price lines.
import type { IChartApi, ISeriesApi } from "lightweight-charts";
import type { api, ApiResponse } from "./api";
import type { LocalDrawing } from "./drawingstate";
import type { Toggles } from "./prefs";
import { resolveDrawingIndex } from "./undo";

type Setup = ApiResponse<typeof api, "listSetups">["setups"][number];

// One library price line on the axis.
export interface RayAxisLabel {
  key: string;
  price: number;
  y: number;
  bg: string;
  fg: string;
}

export interface HandRayPaint {
  // Changed: drawn on, and one label pushed per visible
  // horizontal ray. Everything below is only read.
  readonly ctx: CanvasRenderingContext2D;
  readonly libLabels: Pick<RayAxisLabel[], "push">;

  readonly chart: Pick<IChartApi, "timeScale">;
  readonly candles: Pick<ISeriesApi<"Candlestick">, "priceToCoordinate">;
  // Mutable array type only because resolveDrawingIndex takes one.
  readonly drawings: LocalDrawing[];
  readonly setups: readonly Pick<
    Setup,
    "drawingId" | "status" | "entryPrice"
  >[];
  readonly selectedId: number | null;
  readonly selectedIdx: number | null;
  readonly candidateIdx: number | null;
  readonly pickHoverId: number | null;
  // Only whether a ray is being placed: anchor dots hide then.
  readonly drawAim: object | null;
  // Exit-ray pick, TP/SL pick, and either one on.
  readonly pick: {
    readonly kind: string;
    readonly candidateId: number | null;
    readonly setupId: number;
  } | null;
  readonly pp: { readonly setupId: number } | null;
  readonly limited: boolean;
  readonly t: Readonly<Pick<Toggles, "positions">>;
  readonly C: Readonly<Record<"setupLiveLine", string>>;
  readonly w: number;
  readonly axisW: number;
  readonly paneH: number;
  // Bar spacing in pixels.
  readonly sp: number;
  // Fractional anchor idx -> x (Tony Dec 26 2026): drawing
  // anchors keep their exact time on every timeframe, so
  // idx is fractional and the library's logicalToCoordinate
  // (0 for non-integers) cannot place them.
  readonly xAtFractionalLogical: (logical: number) => number | null;
}

// Hand drawings
export function paintHandRays({
  ctx, libLabels, chart, candles, drawings, setups, selectedId,
  selectedIdx, candidateIdx, pickHoverId, drawAim, pick, pp, limited,
  t, C, w, axisW, paneH, sp, xAtFractionalLogical,
}: HandRayPaint): void {
  const suByDrawing = new Map(setups.map((x) => [x.drawingId, x]));
  // Selection/candidate are index identity: id equality
  // alone lights the newest duplicate-id drawing's anchors
  // even when the older one was clicked (Tony Dec 21 2026:
  // click trend, horizontal anchors stayed).
  const selectedAt = resolveDrawingIndex(
    drawings,
    selectedId,
    selectedIdx,
  );
  const candidateAt = resolveDrawingIndex(
    drawings,
    pick?.candidateId ?? null,
    candidateIdx,
  );
  for (let di = 0; di < drawings.length; di++) {
    const d = drawings[di]!;
    const selected = di === selectedAt;
    const suForLine = suByDrawing.get(d.id);
    // Hand drawings always paint, even coincident with a
    // painted exit or computed trend. Suppression is only
    // for computed candidates (above).
    // Pick mode (core): eligible rays glow amber, setup ray
    // mutes (not pickable), candidate/hover brighter, other
    // rays dim while drawing a fresh exit ray.
    const isCand = di === candidateAt;
    const isSetupLine = pick?.setupId === d.id;
    const eligible = pick?.kind === "existing" && !isSetupLine;
    ctx.shadowColor = isCand || eligible ? "rgba(255,183,77,0.8)" : "transparent";
    ctx.shadowBlur = isCand ? 10 : eligible ? (pickHoverId === d.id ? 10 : 6) : 0;
    ctx.strokeStyle = pp
      ? d.id === pp.setupId
        ? "rgba(209,212,220,0.55)"
        : "rgba(255,255,255,0.18)"
      : pick
        ? isCand
          ? "#ffb74d"
          : isSetupLine
            ? "rgba(209,212,220,0.35)"
            : eligible
              ? pickHoverId === d.id
                ? "#ffb74d"
                : "rgba(255,183,77,0.85)"
              : "rgba(255,255,255,0.35)"
        : suForLine && suForLine.status === "live" && t.positions
            ? C.setupLiveLine // muted but readable: line that put us in
            : "#ffffff"; // diagram color: white (blue is the aim cursor)
    ctx.lineWidth = isCand
      ? 3
      : eligible
        ? pickHoverId === d.id
          ? 3
          : 2.5
        : selected && !limited
          ? 2
          : 1.5;
    ctx.setLineDash([]);
    ctx.beginPath();
    if (d.type === "h") {
      const y = candles.priceToCoordinate(d.a.price);
      if (y !== null) {
        const x = xAtFractionalLogical(d.a.idx);
        ctx.moveTo(x === null ? 0 : x, y);
        ctx.lineTo(w - axisW, y);
      }
    } else if (d.b) {
      const x1 = xAtFractionalLogical(d.a.idx);
      const y1 = candles.priceToCoordinate(d.a.price);
      const x2 = xAtFractionalLogical(d.b.idx);
      const y2 = candles.priceToCoordinate(d.b.price);
      if (x1 !== null && y1 !== null && x2 !== null && y2 !== null) {
        ctx.moveTo(x1, y1);
        const rx = w - axisW;
        const slope =
          (Math.log(d.b.price) - Math.log(d.a.price)) / (d.b.idx - d.a.idx || 1);
        const bars = (rx - x2) / Math.max(1, sp);
        const yEdge = candles.priceToCoordinate(d.b.price * Math.exp(slope * bars));
        ctx.lineTo(rx, yEdge === null ? y2 : yEdge);
      }
    }
    ctx.stroke();
    ctx.shadowBlur = 0;
    ctx.shadowColor = "transparent";
    // Horizontal Ray price label (Tony Dec 20 2026): every
    // horizontal ray carries its price on the axis, in the
    // ray's own diagram color, white background black text,
    // as a library price line so the label design is the
    // current-price label's own (Tony: "The padding or
    // margin is off and shading extends further. Reuse
    // library objects when possible"; the hand-painted
    // copy filled the whole axis width). Blue briefly
    // replaced white here and on the ray stroke; Tony
    // reverted it same day ("I meant the cursor when
    // placing the drawings") - blue is the aim cursor.
    // Selection (blue anchor dots) and pick amber are states,
    // not the ray's color, so the label stays white while
    // selected. Trend rays get none, their price is not
    // constant. The library aligns it against the
    // last-price label; painted labels stack around it
    // (axislabels.ts). Off-pane rays show no label (the
    // line itself is not visible; TP/SL clamp instead
    // because a position price must stay readable). A live
    // setup whose entry price is this ray's price already
    // shows the blue entry label there, so no duplicate
    // white label stacks under it; with Positions off or
    // in pick mode the entry label is not shown and the
    // ray's own is.
    if (d.type === "h") {
      const y = candles.priceToCoordinate(d.a.price);
      const entryDup =
        !limited &&
        suForLine?.status === "live" &&
        t.positions &&
        suForLine.entryPrice === d.a.price;
      if (y !== null && y >= 0 && y <= paneH && !entryDup) {
        libLabels.push({
          key: `ray:${d.id}`,
          price: d.a.price,
          y,
          bg: "#ffffff",
          fg: "#000000",
        });
      }
    }
    if (isCand || (selected && !limited && !drawAim)) {
      for (const a of d.type === "h" || !d.b ? [d.a] : [d.a, d.b]) {
        const ax = xAtFractionalLogical(a.idx);
        const ay = candles.priceToCoordinate(a.price);
        if (ax !== null && ay !== null) {
          // Solid dot, no inner color (Tony Dec 20 2026):
          // blue for a selected drawing, amber for the
          // exit-pick candidate. No ring, no dark center.
          // Radius 3, half the original 6 (Tony Dec 20
          // 2026: "make the anchor dot half as big").
          ctx.beginPath();
          ctx.arc(ax, ay, 3, 0, 7);
          ctx.fillStyle = isCand ? "#ffb74d" : "#2962ff";
          ctx.fill();
        }
      }
    }
  }
}
