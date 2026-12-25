// Picking on the chart for the setup form (Epic 6.8, moved out of
// App.tsx unchanged): the exit-ray pick (start, cancel, confirm)
// and the TP/SL price pick (start, cancel, confirm, typed price,
// snap override, the textbox mirror, and the pick's pointer
// down/move/up with its snap). Pure gesture rules stay in
// pick.ts, bar slots in cursor.ts, line pricing in manage.ts.
// App.tsx keeps the pick state, the gesture routing (pick first,
// then return), tapping an existing exit ray, the scroll/scale
// lock (applyBaseline), pinch, the chart geometry helpers, and
// the context bar. The snap here is its own copy on purpose, not
// shared with ray placing (rayplacing.ts).
import { useRef, type Dispatch, type RefObject, type SetStateAction } from "react";
import type { IChartApi, ISeriesApi, Logical } from "lightweight-charts";
import type { api, ApiResponse } from "./api";
import { epochAtBarIdx, snapBarIdx, type GlideOrigin } from "./cursor";
import type { DrawKind } from "./drawaim";
import type {
  ExitPickState,
  LocalDrawing,
  useDrawingState,
} from "./drawingstate";
import { TF_SECS } from "./live";
import { linePriceAtEpoch } from "./manage";
import {
  clampToPaneCoords,
  pickDownTransition,
  pickMoveTransition,
  pickUpTransition,
  snapLevel,
  type PickG,
} from "./pick";
import { candleEpoch } from "./setupform.js";
import { dropDrawingOps, removeOneDrawing } from "./undo";

type ChartPayload = ApiResponse<typeof api, "getChart">;
type Candle = ChartPayload["dataset"]["data"][number];
type Timeframe = ChartPayload["tf"];
type DrawingSaves = ReturnType<typeof useDrawingState>;

export interface PricePickState {
  field: "tp" | "sl";
  text: string;
  snapOff: boolean;
  prior: string;
  setupId: number;
}

// The chart store fields the picks touch, and no others.
export interface PricePickStore {
  // Read and changed.
  exitPick: {
    kind: string;
    candidateId: number | null;
    setupId: number;
  } | null;
  pricePick: {
    field: "tp" | "sl";
    setupId: number;
    entryRef: number | null;
    direction: string;
    chosen: boolean;
  } | null;
  pickG: PickG;
  sticky: {
    idx: number;
    logical: number;
    time: number;
    price: number;
    snapLabel: string;
    snapPrice: number | null;
    rsiValue: number | null;
  } | null;
  drawings: LocalDrawing[];
  snapOverride: boolean;
  ctrl: boolean;
  shift: boolean;
  // Changed only.
  pickHoverId: number | null;
  cursorX: number | null;
  cursorY: number | null;
  rsiCursorValue: number | null;
  snapPrice: number | null;
  inspecting: boolean;
  glideDrag: boolean;
  glideFrom: GlideOrigin | null;
  mouseCursor: boolean;
  lastClient: { x: number; y: number } | null;
  pinching: boolean;
  touchActive: boolean;
  touchCrosshairGuard: boolean;
  // Read only.
  readonly chart: Pick<
    IChartApi,
    "applyOptions" | "clearCrosshairPosition" | "timeScale"
  > | null;
  readonly series: Pick<
    ISeriesApi<"Candlestick">,
    "coordinateToPrice" | "priceToCoordinate"
  > | null;
  readonly data: readonly Candle[];
  readonly dataEpochs: number[];
  readonly tf: Timeframe;
  readonly axisW: number;
}

export interface PricePickDeps {
  S: PricePickStore;
  // Pick state as rendered, its latest-value refs, its setters.
  exitPick: ExitPickState | null;
  exitPickRef: Readonly<RefObject<ExitPickState | null>>;
  setExitPick: Dispatch<SetStateAction<ExitPickState | null>>;
  pricePick: PricePickState | null;
  pricePickRef: Readonly<RefObject<PricePickState | null>>;
  setPricePick: Dispatch<SetStateAction<PricePickState | null>>;
  // Setup form: the open setup, the fields read, the ones set.
  setupFor: { readonly drawing: LocalDrawing } | null;
  suTp: string;
  setSuTp: (tp: string) => void;
  suSl: string;
  setSuSl: (sl: string) => void;
  suEntry: string;
  suTrigger: string;
  suDirection: string;
  suExit: string;
  setSuExit: (exit: string) => void;
  suExitLine: string;
  setSuExitLine: (line: string) => void;
  setSuSpec: (spec: string) => void;
  setSuDone: (done: string) => void;
  setMenu: (menu: null) => void;
  setIndsOpen: (open: boolean) => void;
  setTfMenuOpen: (open: boolean) => void;
  // Shared with the other chart gestures.
  chartElRef: RefObject<HTMLDivElement | null>;
  chartWrapRef: RefObject<HTMLDivElement | null>;
  pointersRef: RefObject<Map<number, { x: number; y: number }>>;
  pinchRef: RefObject<object | null>; // only cleared here
  lastTouchAtRef: RefObject<number>;
  clearLongPress: () => void;
  beginPinch: () => void;
  pinchMove: (e: PointerEvent) => void;
  applyBaseline: () => void;
  // Ray placing (rayplacing.ts): an exit ray can be drawn.
  startDrawAim: (kind: DrawKind) => void;
  endDrawAim: () => void;
  // Chart geometry.
  fractionalLogicalAt: (x: number) => number | null;
  // Painting and readouts.
  draw: () => void;
  scheduleDraw: () => void;
  showOhlc: (r: Candle | null) => void;
  debugLog: (event: string, detail?: string) => void;
  debugEventDetail: (e: PointerEvent) => string;
  // Phantom-finger census (Epic 1.7): App owns the touch census;
  // these handlers report their fingers like the main pane.
  noteTouchDown: (pointerId: number, x: number, y: number) => void;
  noteTouchUp: (pointerId: number) => void;
  // Discarding a drawn exit ray on cancel (drawingstate.ts).
  selectDrawingIndex: (di: number | null) => void;
  undoStackRef: DrawingSaves["undoStackRef"];
  cancelledTempRef: DrawingSaves["cancelledTempRef"];
  deleteMut: Pick<DrawingSaves["deleteMut"], "mutate">;
  syncCount: DrawingSaves["syncCount"];
  syncUndoCounts: DrawingSaves["syncUndoCounts"];
}

// Call once per App render with that render's values: the form
// fields, pick state and functions are read by closure, as they
// were inside App.
export function usePricePick({
  S,
  exitPick,
  exitPickRef,
  setExitPick,
  pricePick,
  pricePickRef,
  setPricePick,
  setupFor,
  suTp,
  setSuTp,
  suSl,
  setSuSl,
  suEntry,
  suTrigger,
  suDirection,
  suExit,
  setSuExit,
  suExitLine,
  setSuExitLine,
  setSuSpec,
  setSuDone,
  setMenu,
  setIndsOpen,
  setTfMenuOpen,
  chartElRef,
  chartWrapRef,
  pointersRef,
  pinchRef,
  lastTouchAtRef,
  clearLongPress,
  beginPinch,
  pinchMove,
  applyBaseline,
  startDrawAim,
  endDrawAim,
  fractionalLogicalAt,
  draw,
  scheduleDraw,
  showOhlc,
  debugLog,
  debugEventDetail,
  noteTouchDown,
  noteTouchUp,
  selectDrawingIndex,
  undoStackRef,
  cancelledTempRef,
  deleteMut,
  syncCount,
  syncUndoCounts,
}: PricePickDeps) {
  const mirrorRafRef = useRef(0);

  // Pick exit ray on chart (core startExitPick/cancel/confirm):
  // pane collapses to the context bar (setupFor stays mounted,
  // hidden, so form state + scroll return intact), chart UI
  // limits, rays highlight, Draw arms its tool. X restores the
  // prior exit and discards an unconfirmed drawn ray; the check
  // confirms a tapped or freshly drawn ray alike.
  function startExitPick(kind: "existing" | "draw_t" | "draw_h") {
    if (exitPick || !setupFor) return;
    const setupId = setupFor.drawing.id;
    const priorLineNum = Number(suExitLine);
    const candidateId =
      kind === "existing" &&
      suExitLine &&
      priorLineNum !== setupId &&
      S.drawings.some((d) => d.id === priorLineNum)
        ? priorLineNum
        : null;
    setExitPick({
      kind,
      candidateId,
      priorExit: suExit,
      priorLine: suExitLine,
      setupId,
    });
    S.exitPick = { kind, candidateId, setupId };
    S.pickHoverId = null;
    S.sticky = null;
    S.cursorX = null;
    S.cursorY = null;
    S.rsiCursorValue = null;
    S.snapPrice = null;
    setMenu(null);
    setIndsOpen(false);
    setTfMenuOpen(false);
    setSuExit(kind);
    setSuSpec("");
    setSuDone("");
    debugLog("exit-pick-start", `kind=${kind} candidate=${candidateId ?? "-"}`);
    // Draw options arm center-seeded aiming (drag moves, tap
    // confirms each anchor, candidate recorded on confirm);
    // existing-ray pick just arms nothing.
    if (kind === "draw_t" || kind === "draw_h") {
      startDrawAim(kind === "draw_t" ? "t" : "h");
    } else {
      endDrawAim();
      draw();
    }
  }
  function endExitPick() {
    setExitPick(null);
    S.exitPick = null;
    S.pickHoverId = null;
    endDrawAim();
    draw();
  }
  function cancelExitPick() {
    const pickState = exitPickRef.current;
    if (!pickState) return;
    if (pickState.kind !== "existing" && pickState.candidateId !== null) {
      const cid = pickState.candidateId;
      undoStackRef.current = dropDrawingOps(undoStackRef.current, cid);
      syncUndoCounts();
      S.drawings = removeOneDrawing(S.drawings, cid);
      if (cid > 0) deleteMut.mutate(cid);
      else cancelledTempRef.current.add(cid);
      syncCount();
    }
    selectDrawingIndex(
      S.drawings.findIndex((x) => x.id === pickState.setupId),
    );
    setSuExit(pickState.priorExit);
    setSuExitLine(pickState.priorLine);
    endExitPick();
  }
  function confirmExitPick() {
    const pickState = exitPickRef.current;
    if (!pickState || pickState.candidateId === null) return;
    setSuExit(pickState.kind);
    setSuExitLine(String(pickState.candidateId));
    setSuSpec("");
    setSuDone("");
    selectDrawingIndex(
      S.drawings.findIndex((x) => x.id === pickState.setupId),
    );
    endExitPick();
  }

  // Pick TP/SL price on chart: same collapse as exit pick.
  // Centered cursor (Tony Dec 19 2026): the cursor is the
  // sticky cursor object, borrowed for the pick, and it is
  // ALWAYS up. On collapse it seeds centered in the pane:
  // blank field = center price, textbox stays blank (not
  // chosen, check hidden, typing still possible); existing
  // TP/SL = centered x at that price, textbox carries it.
  // X restores prior, check writes the textbox back into the
  // field. Nothing is saved until the setup itself saves.
  function seedPickCursor(price: number | null) {
    const chart = S.chart;
    const candles = S.series;
    const chartEl = chartElRef.current;
    const last = S.data[S.data.length - 1];
    if (!last) {
      S.sticky = null;
      return;
    }
    let logical = S.data.length - 1;
    let seedPrice = price ?? last.close;
    if (chart && candles && chartEl) {
      let timeH = 0;
      try {
        timeH = chart.timeScale().height() || 0;
      } catch {
        timeH = 0;
      }
      const paneW = Math.max(0, chartEl.clientWidth - S.axisW);
      const paneH = Math.max(0, chartEl.clientHeight - timeH);
      const centerLogical = fractionalLogicalAt(paneW / 2);
      if (centerLogical !== null) logical = centerLogical;
      if (price === null) {
        const centerPrice = candles.coordinateToPrice(paneH / 2);
        if (centerPrice !== null && centerPrice > 0)
          seedPrice = centerPrice;
      }
    }
    // Horizontal snap (Dec 23 2026): seed stands on the
    // nearest bar-slot center, future slot if the pane is
    // projected there.
    const idx = snapBarIdx(logical, S.data.length);
    S.sticky = {
      idx,
      logical: idx,
      time: epochAtBarIdx(S.dataEpochs, idx, TF_SECS[S.tf]),
      price: seedPrice,
      snapLabel: "",
      snapPrice: null,
      rsiValue: null,
    };
  }
  function stickyCursorPrice(): number | null {
    return S.sticky ? (S.sticky.snapPrice ?? S.sticky.price) : null;
  }
  // Textbox mirror: one setPricePick per animation frame, from
  // S.sticky only, and ONLY called from drag movement (per-move
  // sync re-rendered the whole app). A still tap, pinch, or
  // unmoved centered cursor never writes the textbox.
  function mirrorPricePick() {
    if (!S.pricePick) return;
    S.pricePick.chosen = true;
    const cursorPrice = stickyCursorPrice();
    const text =
      cursorPrice !== null
        ? String(Number(cursorPrice.toPrecision(8)))
        : "";
    if (pricePickRef.current && pricePickRef.current.text !== text)
      debugLog("pick-mirror", `text=${text || "-"}`);
    setPricePick((prev) =>
      prev && prev.text !== text ? { ...prev, text } : prev,
    );
  }
  function scheduleMirror() {
    if (mirrorRafRef.current) return;
    mirrorRafRef.current = requestAnimationFrame(() => {
      mirrorRafRef.current = 0;
      mirrorPricePick();
    });
  }
  function cancelMirror() {
    if (mirrorRafRef.current) cancelAnimationFrame(mirrorRafRef.current);
    mirrorRafRef.current = 0;
  }
  function startPricePick(field: "tp" | "sl") {
    // No direction needed: TP is always green, SL always red.
    if (exitPick || pricePick || !setupFor) return;
    const prior = field === "tp" ? suTp : suSl;
    const priorNum = Number(prior);
    const seeded = prior.trim() !== "" && priorNum > 0 ? priorNum : null;
    const setupId = setupFor.drawing.id;
    // Blank/invalid prior: textbox blank, centered cursor
    // unchosen. Existing price: textbox carries it, check up.
    setPricePick({
      field,
      text: seeded !== null ? prior : "",
      snapOff: false,
      prior,
      setupId,
    });
    S.snapOverride = false;
    // Entry reference for the left-label percent: the fill
    // when live, else the entry line priced at the latest
    // bar (projected entry now), line-limit buffer applied
    // inside the line like the resting twin. Direction flips
    // the sign for shorts (TP reads +, SL reads -).
    const fill = Number(suEntry);
    let entryRef: number | null =
      suEntry.trim() !== "" && fill > 0 ? fill : null;
    if (entryRef === null) {
      const d =
        S.drawings.find((x) => x.id === setupId) ?? setupFor.drawing;
      const last = S.data[S.data.length - 1];
      if (d && last) {
        const linePrice =
          d.type === "h" || !d.b
            ? d.a.price
            : linePriceAtEpoch(
                { a: d.a, b: d.b },
                candleEpoch(last),
              );
        const buffer =
          suTrigger === "line_limit"
            ? suDirection === "short"
              ? 0.997
              : 1.003
            : 1;
        if (linePrice > 0) entryRef = linePrice * buffer;
      }
    }
    S.pricePick = {
      field,
      setupId,
      entryRef,
      direction: suDirection,
      chosen: seeded !== null,
    };
    S.pickG = { k: "idle" };
    // No finger is on the chart while tapping the pane textbox;
    // dropping tracked touches keeps a stale id from reading as
    // a pinch partner on the first pick touch.
    pointersRef.current.clear();
    pinchRef.current = null;
    S.pinching = false;
    S.mouseCursor = false;
    S.chart?.clearCrosshairPosition();
    clearLongPress();
    seedPickCursor(seeded);
    S.cursorX = null;
    S.cursorY = null;
    S.rsiCursorValue = null;
    S.snapPrice = null;
    setMenu(null);
    setIndsOpen(false);
    setTfMenuOpen(false);
    endDrawAim(); // applyBaseline locks pan/axis while picking
    debugLog("pick-start", `field=${field} prior=${prior || "-"} seeded=${seeded ?? "-"}`);
    draw();
  }
  function endPricePick() {
    debugLog("pick-end", `field=${S.pricePick?.field ?? "-"} text=${pricePickRef.current?.text || "-"}`);
    cancelMirror();
    S.chart?.clearCrosshairPosition();
    setPricePick(null);
    S.pricePick = null;
    S.pickG = { k: "idle" };
    S.snapOverride = false;
    // Borrowed sticky returns empty: no pick cursor left
    // standing on the chart after the pick.
    S.sticky = null;
    S.inspecting = false;
    S.glideDrag = false;
    S.glideFrom = null;
    S.cursorX = null;
    S.cursorY = null;
    S.rsiCursorValue = null;
    S.snapPrice = null;
    endDrawAim();
    draw();
  }
  function cancelPricePick() {
    const pickState = pricePickRef.current;
    debugLog("pick-cancel", `field=${pickState?.field ?? "-"} prior=${pickState?.prior || "-"}`);
    if (!pickState) return;
    if (pickState.field === "tp") setSuTp(pickState.prior);
    else setSuSl(pickState.prior);
    selectDrawingIndex(
      S.drawings.findIndex((x) => x.id === pickState.setupId),
    );
    endPricePick();
  }
  function confirmPricePick() {
    const pickState = pricePickRef.current;
    if (!pickState) return;
    // The textbox is the chosen value (drag movement or
    // typing wrote it); an unmoved centered cursor confirms
    // nothing, blank/invalid text is a no-op.
    const price = Number(pickState.text);
    debugLog("pick-confirm", `field=${pickState.field} text=${pickState.text || "-"}`);
    if (pickState.text.trim() === "" || !(price > 0)) return;
    const value = String(Number(price.toPrecision(8)));
    if (pickState.field === "tp") setSuTp(value);
    else setSuSl(value);
    setSuSpec("");
    setSuDone("");
    selectDrawingIndex(
      S.drawings.findIndex((x) => x.id === pickState.setupId),
    );
    endPricePick();
  }
  // Typing in the context-bar textbox overrides the cursor
  // (line follows the typed price in place, snap label drops);
  // blank/invalid text (incl. the clear icon) leaves the
  // cursor standing where it is. The next drag movement
  // fills the textbox again; a still tap never does.
  function editPricePickText(text: string) {
    debugLog("pick-type", `text=${text || "-"}`);
    cancelMirror(); // a pending mirror must not rewrite typing
    const num = Number(text);
    if (S.pricePick && S.sticky && text.trim() !== "" && num > 0) {
      S.sticky = { ...S.sticky, price: num, snapLabel: "", snapPrice: null };
      S.pricePick.chosen = true;
    } else if (S.pricePick && text.trim() === "") {
      // Cleared textbox: no chosen price, no percent (the
      // cursor itself stands, per the centered paradigm).
      S.pricePick.chosen = false;
    }
    S.cursorX = null;
    S.cursorY = null;
    S.rsiCursorValue = null;
    S.snapPrice = null;
    setPricePick((prev) => (prev ? { ...prev, text } : prev));
    draw();
  }
  // Magnet toggle (mobile, no Shift key): snap override on =
  // next drag movement is a free price for a buffer.
  function toggleSnapOverride() {
    S.snapOverride = !S.snapOverride;
    debugLog("pick-snap-toggle", `snapOff=${S.snapOverride ? 1 : 0}`);
    setPricePick((prev) =>
      prev ? { ...prev, snapOff: S.snapOverride } : prev,
    );
    draw();
  }

  // ---- TP/SL pick gesture: one owner (pick.ts transitions) ----
  // snapAt is the only cursor writer in pick paths: chart
  // coords clamped to the pane (price axis + time axis
  // excluded), raw price, horizontal snap to the nearest
  // bar-slot center (future slots included, Dec 23 2026),
  // price snap to that candle's OHLC+M within 24px touch /
  // 14px mouse unless Shift/Ctrl/magnet frees it; a future
  // slot has no candle, so the price stays free.
  function snapAt(x: number, y: number, touch: boolean) {
    const chart = S.chart;
    const candles = S.series;
    const chartEl = chartElRef.current;
    if (!chart || !candles || !chartEl || S.data.length === 0) return null;
    let timeH = 0;
    try {
      timeH = chart.timeScale().height() || 0;
    } catch {
      timeH = 0;
    }
    const pt = clampToPaneCoords(
      x,
      y,
      Math.max(0, chartEl.clientWidth - S.axisW),
      Math.max(0, chartEl.clientHeight - timeH),
    );
    const fractional = fractionalLogicalAt(pt.x);
    if (fractional === null) return null;
    const idx = snapBarIdx(fractional, S.data.length);
    const raw = candles.coordinateToPrice(pt.y) as number | null;
    const r = S.data[idx];
    if (raw === null || !(raw > 0)) return null;
    const free = S.ctrl || S.shift || S.snapOverride;
    const levels = (
      r
        ? ([
            ["O", r.open],
            ["H", r.high],
            ["L", r.low],
            ["C", r.close],
            ["M", (r.open + r.close) / 2],
          ] as [string, number][])
        : []
    ).flatMap(([label, price]) => {
      const ly = candles.priceToCoordinate(price);
      return ly === null ? [] : [{ label, price, y: ly }];
    });
    const snap = snapLevel(levels, pt.y, touch ? 24 : 14, free);
    showOhlc(r ?? null);
    return {
      x: pt.x,
      y: pt.y,
      sticky: {
        idx,
        logical: idx,
        time: epochAtBarIdx(S.dataEpochs, idx, TF_SECS[S.tf]),
        price: raw,
        snapLabel: snap.snapLabel,
        snapPrice: snap.snapPrice,
        rsiValue: null,
      },
    };
  }
  function pickDown(e: PointerEvent) {
    const touch = e.pointerType === "touch";
    S.touchCrosshairGuard = touch;
    S.ctrl = e.ctrlKey;
    S.shift = e.shiftKey;
    S.lastClient = { x: e.clientX, y: e.clientY };
    if (touch) {
      pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      noteTouchDown(e.pointerId, e.clientX, e.clientY);
      S.touchActive = true;
      lastTouchAtRef.current = Date.now();
    }
    const t = pickDownTransition(S.pickG, {
      id: e.pointerId,
      touch,
      button: e.button,
      x: e.clientX,
      y: e.clientY,
      pointers: pointersRef.current.size,
    });
    S.pickG = t.g;
    if (t.effect === "ignore") {
      debugLog("pick-down-ignore", debugEventDetail(e));
      return;
    }
    // The pick owns the chart: capture + full lock +
    // preventDefault/stopPropagation, so neither the library
    // nor compat mouse events compete with the gesture.
    e.preventDefault();
    e.stopPropagation();
    S.chart?.applyOptions({ handleScroll: false, handleScale: false });
    try {
      chartWrapRef.current?.setPointerCapture(e.pointerId);
    } catch {
      /* capture is best-effort */
    }
    if (t.effect === "pinch") {
      S.pinching = true;
      beginPinch();
    }
    // "pending": down alone never moves the centered cursor
    // or writes the textbox; only movement past the
    // threshold does. Still tap/hold release is a no-op.
    debugLog("pick-down", `${debugEventDetail(e)} effect=${t.effect}`);
    draw();
  }
  function pickMove(e: PointerEvent) {
    const touch = e.pointerType === "touch";
    if (!touch) S.touchCrosshairGuard = false;
    S.ctrl = e.ctrlKey;
    S.shift = e.shiftKey;
    S.lastClient = { x: e.clientX, y: e.clientY };
    if (touch && pointersRef.current.has(e.pointerId))
      pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const t = pickMoveTransition(S.pickG, {
      id: e.pointerId,
      touch,
      x: e.clientX,
      y: e.clientY,
      startPrice: S.sticky?.price ?? 0,
      startLogical: S.sticky?.logical ?? 0,
    });
    S.pickG = t.g;
    if (t.effect === "ignore") {
      debugLog("pick-move-ignore", debugEventDetail(e));
      return;
    }
    if (t.effect === "pinch") {
      pinchMove(e);
      debugLog("pick-move-pinch", debugEventDetail(e));
      return;
    }
    e.preventDefault();
    // Relative drag only: data-space origin re-projected
    // every move + pointer delta, so refetch autoscale/
    // resize cannot jump it, the cursor never jumps to the
    // finger, and the raw (unsnapped) start price means no
    // dead zone then hop off the snapped level.
    if (t.g.k === "drag" && S.chart && S.series) {
      const sx = S.chart
        .timeScale()
        .logicalToCoordinate(t.g.startLogical as Logical);
      const sy = S.series.priceToCoordinate(t.g.startPrice);
      if (sx !== null && sy !== null) {
        const hit = snapAt(
          sx + (e.clientX - t.g.ox),
          sy + (e.clientY - t.g.oy),
          touch,
        );
        if (hit) S.sticky = hit.sticky;
      }
    }
    if (S.pricePick) S.pricePick.chosen = true;
    debugLog("pick-move", `${debugEventDetail(e)} effect=${t.effect}`);
    scheduleDraw();
    // Movement is the only chart writer of the textbox.
    scheduleMirror();
  }
  function pickUp(e: PointerEvent) {
    const touch = e.pointerType === "touch";
    if (touch) {
      pointersRef.current.delete(e.pointerId);
      noteTouchUp(e.pointerId);
      lastTouchAtRef.current = Date.now();
      S.touchCrosshairGuard = true;
      if (pointersRef.current.size === 0) {
        S.touchActive = false;
        S.chart?.clearCrosshairPosition();
      }
    }
    const t = pickUpTransition(S.pickG, {
      id: e.pointerId,
      type: e.type === "pointercancel" ? "pointercancel" : "pointerup",
      pointersLeft: pointersRef.current.size,
    });
    S.pickG = t.g;
    if (t.effect === "pinch-end") {
      pinchRef.current = null;
      S.pinching = false;
      applyBaseline();
    } else if (t.effect === "keep" || t.effect === "noop") {
      // Release never applies its coords. "keep": last drag
      // move stands. "noop": still tap/hold changed nothing,
      // cursor and textbox untouched. Baseline keeps pan/
      // axis off while the pick is still up.
      applyBaseline();
    }
    debugLog(`pick-${e.type}`, `${debugEventDetail(e)} effect=${t.effect}`);
    // Only a drag that actually moved mirrors on release;
    // a no-op tap must not write the centered price.
    if (t.effect === "keep") mirrorPricePick();
    draw();
  }

  return {
    startExitPick,
    cancelExitPick,
    confirmExitPick,
    startPricePick,
    cancelPricePick,
    confirmPricePick,
    editPricePickText,
    toggleSnapOverride,
    pickDown,
    pickMove,
    pickUp,
  };
}
