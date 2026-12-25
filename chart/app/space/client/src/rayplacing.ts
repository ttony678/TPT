// Placing rays (Epic 6.8, moved out of App.tsx unchanged): the
// tool toggle, starting and ending an aim, the aim cursor and its
// snap, confirming an anchor, and the aim's pointer down/move/up.
// Pure gesture rules stay in drawaim.ts, clamping and level snap
// in pick.ts, bar slots in cursor.ts, undo ops in undo.ts, saves
// in drawingstate.ts. App.tsx keeps the aim state, the gesture
// routing (aim first, then return), the scroll/scale lock
// (applyBaseline), pinch, and the chart geometry helpers. The
// snap here is its own copy on purpose, not shared with the TP/SL
// pick (pricepick.ts).
import { useRef, type Dispatch, type RefObject, type SetStateAction } from "react";
import type { IChartApi, ISeriesApi } from "lightweight-charts";
import type { api, ApiResponse } from "./api";
import { epochAtBarIdx, snapBarIdx } from "./cursor";
import { fmtDebugNum } from "./debuglog";
import {
  aimAnchorOf,
  aimNextStage,
  drawDownTransition,
  drawMoveTransition,
  drawUpTransition,
  type AimCursor,
  type DrawG,
  type DrawKind,
} from "./drawaim";
import type {
  Anchor,
  ExitPickState,
  LocalDrawing,
  useDrawingState,
} from "./drawingstate";
import { TF_SECS } from "./live";
import { clampToPaneCoords, snapLevel } from "./pick";
import { nextTempDrawingId } from "./undo";

type ChartPayload = ApiResponse<typeof api, "getChart">;
type Candle = ChartPayload["dataset"]["data"][number];
type Timeframe = ChartPayload["tf"];
type DrawingSaves = ReturnType<typeof useDrawingState>;

// The chart store fields ray placing touches, and no others.
export interface RayPlacingStore {
  // Read and changed.
  drawAim: {
    kind: DrawKind;
    stage: 1 | 2;
    cursor: AimCursor | null;
    first: Anchor | null;
  } | null;
  drawG: DrawG;
  // The placed ray is pushed on.
  readonly drawings: Pick<LocalDrawing[], "push" | "length">;
  // candidateId only: the ray just drawn for an exit pick.
  readonly exitPick: { candidateId: number | null } | null;
  ctrl: boolean;
  shift: boolean;
  // Changed only.
  candidateIdx: number | null;
  lastClient: { x: number; y: number } | null;
  pinching: boolean;
  touchActive: boolean;
  touchCrosshairGuard: boolean;
  // Read only.
  readonly chart: Pick<
    IChartApi,
    "applyOptions" | "clearCrosshairPosition"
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

export interface RayPlacingDeps {
  S: RayPlacingStore;
  // The armed tool as rendered, and its setters.
  mode: DrawKind | null;
  setModeState: (mode: DrawKind | null) => void;
  setPending: (pending: boolean) => void;
  setAimDragging: (dragging: boolean) => void;
  setExitPick: Dispatch<SetStateAction<ExitPickState | null>>;
  setMenu: (menu: null) => void;
  setIndsOpen: (open: boolean) => void;
  setTfMenuOpen: (open: boolean) => void;
  setNotice: (notice: string) => void;
  // Shared with the other chart gestures.
  chartElRef: RefObject<HTMLDivElement | null>;
  chartWrapRef: RefObject<HTMLDivElement | null>;
  isMobileRef: Readonly<RefObject<boolean>>;
  pointersRef: RefObject<Map<number, { x: number; y: number }>>;
  pinchRef: RefObject<object | null>; // only cleared here
  lastTouchAtRef: RefObject<number>;
  clearLongPress: () => void;
  beginPinch: () => void;
  pinchMove: (e: PointerEvent) => void;
  applyBaseline: () => void;
  // Chart geometry.
  paneTimeH: () => number;
  fractionalLogicalAt: (x: number) => number | null;
  xAtFractionalLogical: (logical: number) => number | null;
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
  // Saving the placed ray (drawingstate.ts).
  selectDrawingIndex: (di: number | null) => void;
  recordUndo: DrawingSaves["recordUndo"];
  cloneDrawing: DrawingSaves["cloneDrawing"];
  syncCount: DrawingSaves["syncCount"];
  createMut: Pick<DrawingSaves["createMut"], "mutate">;
}

// Call once per App render with that render's values: mode and
// the functions are read by closure, as they were inside App.
export function useRayPlacing({
  S,
  mode,
  setModeState,
  setPending,
  setAimDragging,
  setExitPick,
  setMenu,
  setIndsOpen,
  setTfMenuOpen,
  setNotice,
  chartElRef,
  chartWrapRef,
  isMobileRef,
  pointersRef,
  pinchRef,
  lastTouchAtRef,
  clearLongPress,
  beginPinch,
  pinchMove,
  applyBaseline,
  paneTimeH,
  fractionalLogicalAt,
  xAtFractionalLogical,
  draw,
  scheduleDraw,
  showOhlc,
  debugLog,
  debugEventDetail,
  noteTouchDown,
  noteTouchUp,
  selectDrawingIndex,
  recordUndo,
  cloneDrawing,
  syncCount,
  createMut,
}: RayPlacingDeps) {
  // Last temp drawing id issued; nextTempDrawingId keeps ids
  // unique even for two rays confirmed in the same ms.
  const lastTempIdRef = useRef(0);

  // ---- drawing aim (drawaim.ts) ----
  // Tool buttons arm/disarm aiming. Mobile arming seeds the
  // aim cursor in the pane center; desktop arming leaves it
  // null until hover (cursor is the anchor, Tony Dec 21).
  // Either touches NO normal-cursor
  // or pick state: a sticky cursor up before arming is
  // preserved untouched and returns when drawing ends, and
  // the TP/SL pick machine never sees an aim gesture.
  function toggleTool(kind: DrawKind) {
    setMenu(null);
    setIndsOpen(false);
    setTfMenuOpen(false);
    setNotice("");
    if (mode === kind) endDrawAim();
    else startDrawAim(kind);
  }

  function startDrawAim(kind: DrawKind) {
    S.drawAim = { kind, stage: 1, cursor: null, first: null };
    S.drawG = { k: "idle" };
    // No finger is on the chart while tapping the tool
    // button; dropping tracked touches keeps a stale id from
    // reading as a pinch partner on the first aim touch
    // (same guard as startPricePick, own state only).
    pointersRef.current.clear();
    pinchRef.current = null;
    S.pinching = false;
    clearLongPress();
    seedAimCursor();
    setPending(false);
    setAimDragging(false);
    setModeState(kind);
    applyBaseline();
    debugLog("draw-aim-start", `kind=${kind}`);
    draw();
  }

  // End aiming (confirmed, X, tool toggle, Escape, symbol/TF
  // change): clears ONLY aim state and restores the scroll
  // baseline. Idempotent; safe to call when not aiming.
  function endDrawAim() {
    if (!S.drawAim && S.drawG.k === "idle") return;
    debugLog(
      "draw-aim-end",
      `kind=${S.drawAim?.kind ?? "-"} stage=${S.drawAim?.stage ?? "-"}`,
    );
    S.drawAim = null;
    S.drawG = { k: "idle" };
    setPending(false);
    setAimDragging(false);
    setModeState(null);
    applyBaseline();
    draw();
  }

  // Mobile: seed (or reseed for trend anchor 2) the aim
  // cursor in the pane center, snapped exactly like a drag
  // move would leave it there, so an immediate tap confirms
  // the same anchor the cursor shows. Desktop: no seed, the
  // cursor stays null until hover places it at the pointer.
  // No data yet (still loading): cursor stays null and the
  // dataset effect seeds it when bars land (mobile); taps /
  // clicks before then confirm nothing.
  function seedAimCursor() {
    const aim = S.drawAim;
    const chartEl = chartElRef.current;
    if (!aim) return;
    if (!isMobileRef.current) {
      aim.cursor = null;
      return;
    }
    if (!chartEl || S.data.length === 0) return;
    const paneW = Math.max(0, chartEl.clientWidth - S.axisW);
    const paneH = Math.max(0, chartEl.clientHeight - paneTimeH());
    aim.cursor = aimSnapAt(paneW / 2, paneH / 2, isMobileRef.current);
  }

  // Aim snap geometry: chart coords clamped to the pane
  // (price axis + time axis excluded), raw price, horizontal
  // snap to the nearest bar-slot center (future slots
  // included, Dec 23 2026), price snap to that candle's
  // OHLC+M within 24px touch / 14px mouse unless Shift/Ctrl
  // frees it; a future slot has no candle, so no price snap
  // and the OHLC readout blanks. Deliberately its own writer
  // (not pick's snapAt): the only state it touches is the
  // aim cursor it returns plus the OHLC readout.
  function aimSnapAt(x: number, y: number, touch: boolean): AimCursor | null {
    const candles = S.series;
    const chartEl = chartElRef.current;
    if (!candles || !chartEl || S.data.length === 0) return null;
    const pt = clampToPaneCoords(
      x,
      y,
      Math.max(0, chartEl.clientWidth - S.axisW),
      Math.max(0, chartEl.clientHeight - paneTimeH()),
    );
    const fractional = fractionalLogicalAt(pt.x);
    if (fractional === null) return null;
    const idx = snapBarIdx(fractional, S.data.length);
    const raw = candles.coordinateToPrice(pt.y) as number | null;
    const r = S.data[idx];
    if (raw === null || !(raw > 0)) return null;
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
    const snap = snapLevel(levels, pt.y, touch ? 24 : 14, S.ctrl || S.shift);
    showOhlc(r ?? null);
    return {
      idx,
      logical: idx,
      time: epochAtBarIdx(S.dataEpochs, idx, TF_SECS[S.tf]),
      price: raw,
      snapLabel: snap.snapLabel,
      snapPrice: snap.snapPrice,
    };
  }

  // Desktop cursor-is-anchor: aim cursor at the pointer,
  // snapped like any aim move; null outside the pane (price /
  // time axis, off-chart) so no anchor paints there.
  function aimCursorAtEvent(e: PointerEvent): AimCursor | null {
    const chartEl = chartElRef.current;
    if (!chartEl) return null;
    const rect = chartEl.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    if (
      x < 0 ||
      y < 0 ||
      x > chartEl.clientWidth - S.axisW ||
      y > chartEl.clientHeight - paneTimeH()
    )
      return null;
    return aimSnapAt(x, y, e.pointerType === "touch");
  }

  // Confirmed an anchor at the aim cursor (mobile still tap,
  // desktop click release). Trend anchor 1 stores and
  // reseeds (mobile center / desktop hover) for anchor 2; the
  // final anchor creates the drawing (temp id, server save
  // via createMut, exit candidate recorded when this aim is
  // an exit-ray Draw) and ends aiming.
  function confirmAimAnchor() {
    const aim = S.drawAim;
    if (!aim || !aim.cursor) return;
    const anchor = aimAnchorOf(aim.cursor);
    setNotice("");
    debugLog(
      "draw-aim-confirm",
      `kind=${aim.kind} stage=${aim.stage} idx=${anchor.idx} px=${fmtDebugNum(anchor.price)}`,
    );
    if (aimNextStage(aim.kind, aim.stage) === "second") {
      aim.first = anchor;
      aim.stage = 2;
      aim.cursor = null;
      seedAimCursor();
      setPending(true);
      draw();
      return;
    }
    const tempId = nextTempDrawingId(Date.now(), lastTempIdRef.current);
    lastTempIdRef.current = tempId;
    const d: LocalDrawing =
      aim.kind === "h"
        ? { id: tempId, type: "h", a: anchor }
        : { id: tempId, type: "t", a: aim.first ?? anchor, b: anchor };
    S.drawings.push(d);
    selectDrawingIndex(S.drawings.length - 1);
    // Record the create NOW, in draw order, under the temp
    // id (exit candidate included; discarding it on X drops
    // the op in cancelExitPick). Recording on save success
    // made undo pop the oldest ray when the newest save was
    // still in flight (Dec 21). Success remaps temp->server.
    recordUndo({ kind: "create", drawing: cloneDrawing(d) });
    syncCount();
    if (S.exitPick) {
      S.candidateIdx = S.drawings.length - 1;
      S.exitPick.candidateId = d.id;
      setExitPick((prev) => (prev ? { ...prev, candidateId: d.id } : prev));
    }
    endDrawAim();
    createMut.mutate(d);
    draw();
  }

  // Aim gesture handlers: routed FIRST from the generic
  // pointer handlers while aiming and return, so glide /
  // inspect / anchor-drag / tap-select never run mid-aim.
  function drawDown(e: PointerEvent) {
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
    const t = drawDownTransition(S.drawG, {
      id: e.pointerId,
      touch,
      button: e.button,
      x: e.clientX,
      y: e.clientY,
      pointers: pointersRef.current.size,
      desktop: !isMobileRef.current,
    });
    S.drawG = t.g;
    setAimDragging(t.g.k === "drag" || t.g.k === "pinch" || t.g.k === "desktop");
    if (t.effect === "ignore") {
      debugLog("draw-down-ignore", debugEventDetail(e));
      return;
    }
    // The aim owns the chart: capture + full lock +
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
    if (t.effect === "place" && S.drawAim) {
      // Desktop click places the anchor at the pointer; hold
      // + move drags it, release confirms (drawUp).
      S.drawAim.cursor = aimCursorAtEvent(e);
    }
    // Mobile "pending": down alone never moves the centered
    // cursor and never confirms; release decides tap vs drag.
    debugLog("draw-down", `${debugEventDetail(e)} effect=${t.effect}`);
    draw();
  }
  function drawMove(e: PointerEvent) {
    const touch = e.pointerType === "touch";
    if (!touch) S.touchCrosshairGuard = false;
    S.ctrl = e.ctrlKey;
    S.shift = e.shiftKey;
    S.lastClient = { x: e.clientX, y: e.clientY };
    if (touch && pointersRef.current.has(e.pointerId))
      pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const aim = S.drawAim;
    const t = drawMoveTransition(S.drawG, {
      id: e.pointerId,
      touch,
      x: e.clientX,
      y: e.clientY,
      startPrice: aim?.cursor?.price ?? 0,
      startLogical: aim?.cursor?.logical ?? 0,
      desktop: !isMobileRef.current,
    });
    S.drawG = t.g;
    setAimDragging(t.g.k === "drag" || t.g.k === "pinch" || t.g.k === "desktop");
    if (t.effect === "ignore") {
      debugLog("draw-move-ignore", debugEventDetail(e));
      return;
    }
    if (t.effect === "pinch") {
      pinchMove(e);
      debugLog("draw-move-pinch", debugEventDetail(e));
      return;
    }
    if (t.effect === "absolute") {
      // Desktop hover / held drag: cursor follows the pointer
      // absolute (null off-pane). No preventDefault on hover.
      if (aim) aim.cursor = aimCursorAtEvent(e);
      if (t.g.k === "desktop") e.preventDefault();
      scheduleDraw();
      return;
    }
    e.preventDefault();
    // Mobile relative drag only: data-space origin re-projected
    // every move + pointer delta, so refetch autoscale /
    // resize cannot jump it and the cursor never jumps to
    // the finger. Raw (unsnapped) start price: no dead zone
    // then hop off the snapped level.
    if (t.g.k === "drag" && aim && S.series) {
      const sx = xAtFractionalLogical(t.g.startLogical);
      const sy = S.series.priceToCoordinate(t.g.startPrice);
      if (sx !== null && sy !== null) {
        const hit = aimSnapAt(
          sx + (e.clientX - t.g.ox),
          sy + (e.clientY - t.g.oy),
          touch,
        );
        if (hit) aim.cursor = hit;
      }
    }
    debugLog("draw-move", `${debugEventDetail(e)} effect=${t.effect}`);
    scheduleDraw();
  }
  function drawUp(e: PointerEvent) {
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
    const t = drawUpTransition(S.drawG, {
      id: e.pointerId,
      type: e.type === "pointercancel" ? "pointercancel" : "pointerup",
      pointersLeft: pointersRef.current.size,
    });
    S.drawG = t.g;
    setAimDragging(t.g.k === "drag" || t.g.k === "pinch" || t.g.k === "desktop");
    debugLog(`draw-${e.type}`, `${debugEventDetail(e)} effect=${t.effect}`);
    if (t.effect === "pinch-end") {
      pinchRef.current = null;
      S.pinching = false;
      applyBaseline();
    } else if (t.effect === "confirm") {
      // Mobile still tap / desktop click release: anchor at
      // the cursor. Confirming the final anchor ends aiming
      // (baseline restored there); trend anchor 1 reseeds
      // (mobile center / desktop hover) and keeps the lock.
      confirmAimAnchor();
      if (S.drawAim) applyBaseline();
    } else if (t.effect === "keep" || t.effect === "noop") {
      // Drag release leaves the cursor standing; cancel
      // confirms nothing. Baseline keeps scroll off while
      // the aim is still up.
      applyBaseline();
    }
    draw();
  }

  return {
    toggleTool,
    startDrawAim,
    endDrawAim,
    seedAimCursor,
    drawDown,
    drawMove,
    drawUp,
  };
}
