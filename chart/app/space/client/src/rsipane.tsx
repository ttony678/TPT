// RSI lower pane (Epic 6.5, moved out of App.tsx unchanged): the
// collapse state, the RSI/Avg series and cursor readout, the pane
// chart with its touch gestures (pan, pinch, inspect, glide) and
// history warmup, and the pane/strip markup. Pure RSI math stays
// in rsi.ts. App.tsx keeps what the main chart shares: wheelZoom,
// the paint() call into paintRsiReadout and the price-axis width
// match, and the main cursor resets of S.rsiCursorValue.
import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type RefObject,
} from "react";
import {
  createChart,
  CrosshairMode,
  LineStyle,
  PriceScaleMode,
  TrackingModeExitMode,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";
import type { api, ApiResponse } from "./api";
import { barLabel, epochAtBarIdx, futureBarTimes, snapBarIdx } from "./cursor";
import { LONG_PRESS_MS, pinchBegin, pinchRange } from "./gesture";
import { fmtDebugXY } from "./debuglog";
import { TF_SECS } from "./live";
import type { Toggles } from "./prefs";
import {
  clampRsiCursorValue,
  computeRsi,
  computeRsiAvg,
  formatRsi,
  glideRsiCursorValue,
  lastRsiValue,
  parseRsiCollapsed,
  rsiCursorTarget,
  rsiVisibleScaleRange,
  RSI_COLLAPSED_KEY,
  shouldWarmupRsi,
} from "./rsi";
import { candleEpoch } from "./setupform.js";

type ChartPayload = ApiResponse<typeof api, "getChart">;
type Candle = ChartPayload["dataset"]["data"][number];
type Theme = ChartPayload["theme"];
type Timeframe = ChartPayload["tf"];
type RsiToggles = Readonly<Pick<Toggles, "rsi" | "rsiAvg">>;
type DebugLog = (event: string, detail?: string) => void;

// The chart store fields the series and readout touch.
export interface RsiSeriesStore {
  // Read and changed.
  rsiValues: (number | null)[];
  rsiAvgValues: (number | null)[];
  // Read only (the pane chart/series are driven, not replaced).
  readonly rsiChart: IChartApi | null;
  readonly rsiSeries: ISeriesApi<"Line"> | null;
  readonly rsiAvgSeries: ISeriesApi<"Line"> | null;
  readonly rsiFutureSeries: ISeriesApi<"Line"> | null;
  readonly data: Candle[];
  readonly dataEpochs: number[];
  readonly symbol: string;
  readonly tf: Timeframe;
  readonly toggles: RsiToggles;
  readonly hoverIdx: number | null;
  readonly mouseCursor: boolean;
  readonly rsiCursorValue: number | null;
  readonly sticky: { readonly rsiValue: number | null } | null;
}

// The chart store fields the pane chart and its gestures touch.
export interface RsiChartStore {
  // Read and changed: the pane chart itself.
  rsiChart: IChartApi | null;
  rsiSeries: ISeriesApi<"Line"> | null;
  rsiAvgSeries: ISeriesApi<"Line"> | null;
  rsiFutureSeries: ISeriesApi<"Line"> | null;
  rsiAxisW: number;
  // Read and changed: the cursor shared with the main pane.
  sticky: {
    idx: number;
    logical: number;
    time: number;
    price: number;
    snapLabel: string;
    snapPrice: number | null;
    rsiValue: number | null;
  } | null;
  rsiCursorValue: number | null;
  hoverIdx: number | null;
  cursorX: number | null;
  cursorY: number | null;
  snapPrice: number | null;
  snapLabel: string;
  mouseCursor: boolean;
  touchActive: boolean;
  touchCrosshairGuard: boolean;
  // Read only (the main chart's range is set through chart).
  readonly chart: IChartApi | null;
  readonly series: ISeriesApi<"Candlestick"> | null;
  readonly rsiValues: (number | null)[];
  readonly rsiAvgValues: (number | null)[];
  readonly data: Candle[];
  readonly dataEpochs: number[];
  readonly symbol: string;
  readonly tf: Timeframe;
  readonly theme: Theme;
  readonly toggles: RsiToggles;
  readonly axisW: number;
  readonly pricePick: object | null;
  readonly drawAim: object | null;
}

// ---- RSI pane (Dec 24 2026, backlog R1-R5) ----
// White Wilder-14 RSI + yellow 14-period average, computed
// client-side from the loaded closes (rsi.ts). The pane is
// a second small chart time-synced to the main chart: same
// logical range, same bar slots (warmup prefix and future
// projection ride as whitespace), same right-axis width,
// autoscaled range, 20/50/80 guides, normal background
// (no shading, Tony Dec 24). Dates move to the RSI pane's
// time axis while it is expanded; the main time axis hides.
const RSI_COLOR = "#ffffff";
const RSI_AVG_COLOR = "#ffeb3b";

// Pane state, series sync and readout. Call once per App render.
export function useRsiPane({
  S,
  debugLog,
}: {
  S: RsiSeriesStore;
  debugLog: DebugLog;
}) {
  // RSI pane collapsed to a strip (Tony Dec 24 2026, backlog
  // R5): remembered per device in localStorage, never the
  // server toggle set, so desktop can stay open while the
  // phone stays collapsed. The strip still shows the current
  // RSI (and Avg) value; one tap reopens.
  const [rsiCollapsed, setRsiCollapsed] = useState(() => {
    if (typeof window === "undefined") return false;
    try {
      return parseRsiCollapsed(
        window.localStorage.getItem(RSI_COLLAPSED_KEY),
      );
    } catch {
      return false;
    }
  });
  function toggleRsiCollapsed() {
    setRsiCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(RSI_COLLAPSED_KEY, next ? "1" : "0");
      } catch {
        /* per-device memory is best-effort */
      }
      debugLog("rsi-collapse", `collapsed=${next ? 1 : 0}`);
      return next;
    });
  }
  const rsiElRef = useRef<HTMLDivElement | null>(null);
  // Legend labels by the collapse icon: hidden at rest,
  // shown by paint only while the cursor is up (Tony
  // Dec 24 2026; at rest they duplicated the axis pills).
  const rsiLegendRef = useRef<HTMLSpanElement | null>(null);
  const rsiLegendValueRef = useRef<HTMLSpanElement | null>(null);
  const rsiLegendAvgRef = useRef<HTMLSpanElement | null>(null);
  const rsiStripValueRef = useRef<HTMLSpanElement | null>(null);
  const rsiStripAvgRef = useRef<HTMLSpanElement | null>(null);
  // Last painted readout, so a collapse/expand re-render
  // shows the current values immediately instead of a dash
  // until the next paint.
  const rsiReadoutRef = useRef<{ rsi: number | null; avg: number | null }>({
    rsi: null,
    avg: null,
  });
  // Range-sync guard: main <-> RSI logical range mirroring
  // must not echo back and forth.
  const rsiSyncingRef = useRef(false);
  const rsiExpandedRef = useRef(false);
  // Last crosshair position pushed to the RSI pane: paint
  // syncs only on change, or setCrosshairPosition's own
  // crosshair event schedules the next paint forever.
  const rsiCrosshairKeyRef = useRef("");
  // Last free/snap crosshair style pushed to the RSI pane
  // (free cursor Dec 24 2026): horizontal line visible +
  // on-line marker hidden only while the cursor is driven
  // from the RSI pane; applyOptions only on origin flips.
  const rsiCrosshairFreeRef = useRef<boolean | null>(null);
  // RSI pane touch gesture owner (backlog R4): separate from
  // the main pane's pointers/down state so a touch there can
  // never place/select a drawing or poison the main gesture.
  const rsiTouchRef = useRef<{
    pointers: Map<number, { x: number; y: number }>;
    mode: "idle" | "pan" | "inspect" | "glide" | "pinch";
    startX: number;
    startY: number;
    startRange: { from: number; to: number } | null;
    startStickyIdx: number;
    // Cursor RSI value at glide start (stored free value, or
    // the bar's RSI for a main-pane cursor, or null on a
    // warmup/future bar where the finger's own value seeds).
    startStickyRsiValue: number | null;
    moved: boolean;
    downAt: number;
    lpTimer: number | null;
    pinch: {
      dist: number;
      midX: number;
      from: number;
      width: number;
      anchor: number;
      frac: number;
    } | null;
  }>({
    pointers: new Map(),
    mode: "idle",
    startX: 0,
    startY: 0,
    startRange: null,
    startStickyIdx: 0,
    startStickyRsiValue: null,
    moved: false,
    downAt: 0,
    lpTimer: null,
    pinch: null,
  });
  function rsiPoints(values: (number | null)[]) {
    return S.data.map((c, i) => {
      const value = values[i];
      return value === null || value === undefined
        ? { time: c.time as unknown as UTCTimestamp }
        : { time: c.time as unknown as UTCTimestamp, value };
    });
  }
  function rsiFuturePoints() {
    const liveBar = S.data[S.data.length - 1];
    if (!liveBar) return [];
    return futureBarTimes(
      liveBar.time,
      candleEpoch(liveBar),
      TF_SECS[S.tf],
    ).map((time) => ({ time: time as unknown as UTCTimestamp }));
  }
  // Recompute both lines from the loaded closes and push
  // them to the pane chart when it exists. Called on dataset
  // apply, pane mount, and toggle flips; the 1s tick uses
  // updateRsiLive instead (last point only).
  function syncRsiSeries() {
    if (!S.toggles.rsi) return;
    const closes = S.data.map((c) => c.close);
    S.rsiValues = computeRsi(closes);
    S.rsiAvgValues = computeRsiAvg(S.rsiValues);
    if (S.rsiFutureSeries) S.rsiFutureSeries.setData([]);
    if (S.rsiSeries) S.rsiSeries.setData(rsiPoints(S.rsiValues));
    if (S.rsiAvgSeries) {
      S.rsiAvgSeries.setData(rsiPoints(S.rsiAvgValues));
      S.rsiAvgSeries.applyOptions({ visible: S.toggles.rsiAvg });
    }
    if (S.rsiFutureSeries)
      S.rsiFutureSeries.setData(rsiFuturePoints());
  }
  // Live candle: RSI/Avg move with the tick (backlog
  // decision 2, Tony picked live). Recompute is O(bars) on
  // ~500 closes, nothing; only the last point pushes.
  function updateRsiLive() {
    if (!S.toggles.rsi || S.data.length === 0) return;
    const closes = S.data.map((c) => c.close);
    S.rsiValues = computeRsi(closes);
    S.rsiAvgValues = computeRsiAvg(S.rsiValues);
    const liveBar = S.data[S.data.length - 1];
    if (!liveBar) return;
    const time = liveBar.time as unknown as UTCTimestamp;
    const rsi = lastRsiValue(S.rsiValues);
    const avg = lastRsiValue(S.rsiAvgValues);
    try {
      if (S.rsiSeries)
        S.rsiSeries.update(rsi === null ? { time } : { time, value: rsi });
      if (S.rsiAvgSeries)
        S.rsiAvgSeries.update(avg === null ? { time } : { time, value: avg });
    } catch {
      // A dataset swap mid-tick can leave the series a bar
      // behind; the dataset effect re-syncs with setData.
      debugLog("rsi-live-update-skipped", `${S.symbol} ${S.tf}`);
    }
  }
  function syncRsiRange(range: { from: number; to: number } | null) {
    if (!range || !S.rsiChart || rsiSyncingRef.current) return;
    const current = S.rsiChart.timeScale().getVisibleLogicalRange();
    if (
      current &&
      Math.abs(current.from - range.from) < 1e-6 &&
      Math.abs(current.to - range.to) < 1e-6
    )
      return;
    rsiSyncingRef.current = true;
    try {
      S.rsiChart.timeScale().setVisibleLogicalRange(range);
    } catch {
      /* pane mid-mount; create effect re-syncs */
    }
    rsiSyncingRef.current = false;
  }
  // Legend + collapsed-strip readout + RSI crosshair, driven
  // from paint() so cursor, tick, and dataset changes all
  // land in one place. The legend by the collapse icon
  // shows only while the cursor is up, reading the cursor
  // bar (both panes); at rest it is hidden and the
  // right-axis pills carry the live values (Tony Dec 24
  // 2026). The collapsed strip always shows the live
  // value. DOM text/display only, never a re-render per
  // cursor move.
  function paintRsiReadout(showCursor: boolean) {
    if (!S.toggles.rsi) return;
    const current = lastRsiValue(S.rsiValues);
    const currentAvg = lastRsiValue(S.rsiAvgValues);
    rsiReadoutRef.current = { rsi: current, avg: currentAvg };
    // Free RSI cursor (Tony Dec 24 2026): a cursor driven
    // from the RSI pane carries its own vertical value
    // (mouse hover transient, touch sticky stored); a
    // main-pane cursor carries none and the RSI pane keeps
    // reading the cursor bar's RSI. Horizontal is the
    // snapped bar slot either way (rsi.ts rsiCursorTarget).
    const freeValue =
      S.rsiCursorValue ??
      (!S.mouseCursor ? (S.sticky?.rsiValue ?? null) : null);
    const target = rsiCursorTarget({
      showCursor,
      hoverIdx: S.hoverIdx,
      barCount: S.data.length,
      rsiValues: S.rsiValues,
      rsiAvgValues: S.rsiAvgValues,
      freeValue,
      currentRsi: current,
      currentAvg,
    });
    if (rsiLegendRef.current)
      rsiLegendRef.current.style.display =
        target.idx !== null ? "flex" : "none";
    if (rsiLegendValueRef.current)
      rsiLegendValueRef.current.textContent = formatRsi(target.legendRsi);
    if (rsiLegendAvgRef.current)
      rsiLegendAvgRef.current.textContent = formatRsi(target.legendAvg);
    if (rsiStripValueRef.current)
      rsiStripValueRef.current.textContent = formatRsi(current);
    if (rsiStripAvgRef.current)
      rsiStripAvgRef.current.textContent = formatRsi(currentAvg);
    // Vertical cursor line through the RSI pane at the same
    // bar; horizontal line + axis label at the free value
    // when driven from the RSI pane, axis label at the
    // bar's RSI (no horizontal line, on-line marker) when
    // driven from the main pane. Change-only:
    // setCrosshairPosition fires a crosshair event, and
    // pushing it every paint would loop
    // paint -> event -> scheduleDraw -> paint forever.
    if (S.rsiChart && S.rsiSeries) {
      const bar = target.idx !== null ? S.data[target.idx] : undefined;
      const last = S.data[S.data.length - 1];
      // Future slot: date it by extrapolation in the live
      // bar's time format, like the future whitespace, so
      // the free cursor stands there too (legend blanks).
      const time =
        bar?.time ??
        (target.idx !== null && last
          ? futureBarTimes(
              last.time,
              epochAtBarIdx(S.dataEpochs, S.data.length - 1, TF_SECS[S.tf]),
              TF_SECS[S.tf],
              target.idx - (S.data.length - 1),
            ).at(-1)
          : undefined);
      const key =
        time !== undefined && target.crosshairValue !== null
          ? `${target.idx}:${String(time)}:${target.crosshairValue.toFixed(4)}:${target.free ? 1 : 0}`
          : "";
      if (target.free !== rsiCrosshairFreeRef.current) {
        rsiCrosshairFreeRef.current = target.free;
        try {
          S.rsiChart.applyOptions({
            crosshair: {
              vertLine: {
                visible: true,
                labelVisible: true,
                color: "rgba(255,255,255,0.35)",
                style: LineStyle.Dashed,
                width: 1,
              },
              horzLine: {
                visible: target.free,
                labelVisible: true,
                color: "rgba(255,255,255,0.35)",
                style: LineStyle.Dashed,
                width: 1,
              },
            },
          });
          S.rsiSeries.applyOptions({
            crosshairMarkerVisible: !target.free,
          });
        } catch {
          /* pane mid-mount */
        }
      }
      if (key !== rsiCrosshairKeyRef.current) {
        rsiCrosshairKeyRef.current = key;
        rsiSyncingRef.current = true;
        try {
          if (time !== undefined && target.crosshairValue !== null) {
            S.rsiChart.setCrosshairPosition(
              target.crosshairValue,
              time as unknown as UTCTimestamp,
              S.rsiSeries,
            );
          } else {
            S.rsiChart.clearCrosshairPosition();
          }
        } catch {
          /* pane mid-mount */
        }
        rsiSyncingRef.current = false;
      }
    } else {
      rsiCrosshairKeyRef.current = "";
      rsiCrosshairFreeRef.current = null;
    }
  }

  return {
    // Shared by useRsiPaneChart and <RsiPane> below.
    rsiPane: {
      rsiCollapsed,
      toggleRsiCollapsed,
      rsiElRef,
      rsiLegendRef,
      rsiLegendValueRef,
      rsiLegendAvgRef,
      rsiStripValueRef,
      rsiStripAvgRef,
      rsiReadoutRef,
      rsiSyncingRef,
      rsiExpandedRef,
      rsiCrosshairKeyRef,
      rsiCrosshairFreeRef,
      rsiTouchRef,
      syncRsiSeries,
      syncRsiRange,
    },
    rsiExpandedRef,
    // Phantom-finger census (Epic 1.7) reads the pane's touch
    // pointers from App's census/reconcile code.
    rsiTouchRef,
    syncRsiSeries,
    updateRsiLive,
    syncRsiRange,
    paintRsiReadout,
  };
}
type RsiPaneState = ReturnType<typeof useRsiPane>["rsiPane"];

// Pane chart, gestures and warmup. Call once per App render with
// that render's values, after the main chart effects: effects
// read them by closure, as they did inside App.
export function useRsiPaneChart({
  S,
  pane,
  toggles,
  exitPick,
  pricePick,
  symbol,
  tf,
  pageVisible,
  chartQuery,
  historyRef,
  lastTouchAtRef,
  hex,
  debugLog,
  debugEventDetail,
  loadOlderHistory,
  scheduleDraw,
  showOhlc,
  clearCursorToLive,
  dismissSticky,
  barSpacingPx,
  fractionalLogicalAt,
  xAtFractionalLogical,
  wheelZoom,
  noteTouchDown,
  noteTouchUp,
}: {
  S: RsiChartStore;
  pane: RsiPaneState;
  toggles: RsiToggles;
  exitPick: object | null;
  pricePick: object | null;
  symbol: string;
  tf: Timeframe;
  pageVisible: boolean;
  chartQuery: {
    readonly data: Pick<ChartPayload, "symbol" | "tf"> | undefined;
  };
  // Read only: whether older bars are used up for this view.
  historyRef: RefObject<{
    readonly key: string;
    readonly exhausted: boolean;
    readonly capped: boolean;
  } | null>;
  // Written on every touch in the pane.
  lastTouchAtRef: RefObject<number>;
  hex: (theme: Theme, name: string) => string;
  debugLog: DebugLog;
  debugEventDetail: (e: PointerEvent) => string;
  loadOlderHistory: () => Promise<void>;
  scheduleDraw: () => void;
  showOhlc: (r: Candle | null) => void;
  clearCursorToLive: () => void;
  dismissSticky: () => void;
  barSpacingPx: () => number | null;
  fractionalLogicalAt: (x: number) => number | null;
  xAtFractionalLogical: (logical: number) => number | null;
  wheelZoom: (e: WheelEvent, el: HTMLElement) => void;
  // Phantom-finger census (Epic 1.7): App owns the touch census;
  // the pane handlers report their fingers like the main pane.
  noteTouchDown: (pointerId: number, x: number, y: number) => void;
  noteTouchUp: (pointerId: number) => void;
}): boolean {
  const {
    rsiCollapsed,
    rsiElRef,
    rsiSyncingRef,
    rsiExpandedRef,
    rsiCrosshairKeyRef,
    rsiCrosshairFreeRef,
    rsiTouchRef,
    syncRsiSeries,
    syncRsiRange,
  } = pane;
  // RSI pane expanded = RSI on, not collapsed, not picking
  // (backlog R2: the pane hides during TP/SL and exit-ray
  // picking, then returns). Dates sit at the bottom: the
  // main time axis hides while the RSI pane owns them.
  const rsiExpanded =
    toggles.rsi && !rsiCollapsed && exitPick === null && pricePick === null;
  rsiExpandedRef.current = rsiExpanded;
  useEffect(() => {
    S.chart?.applyOptions({ timeScale: { visible: !rsiExpanded } });
    scheduleDraw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rsiExpanded]);

  // RSI history warmup, eventually consistent (Tony Dec 24
  // 2026): first paint uses the normal window; once it has
  // settled, background history chunks (the existing
  // left-edge loader, cached, one at a time) deepen the
  // window to ~500 bars and RSI recomputes over all of it,
  // converging to TradingView's value. Only while RSI is on,
  // so startup with RSI off is untouched. Each landed chunk
  // re-runs this effect for the next; exhausted/capped or a
  // failed chunk (loader backoff + notice) stops the chain.
  useEffect(() => {
    if (!pageVisible) return;
    const payload = chartQuery.data;
    if (!payload || payload.symbol !== symbol || payload.tf !== tf) return;
    if (S.symbol !== symbol || S.tf !== tf) return;
    const hist = historyRef.current;
    const exhausted = Boolean(
      hist?.key === `${symbol}:${tf}` && (hist.exhausted || hist.capped),
    );
    if (
      !shouldWarmupRsi({
        enabled: toggles.rsi,
        loaded: S.data.length,
        exhausted,
      })
    )
      return;
    const timer = window.setTimeout(() => {
      debugLog("rsi-warmup", `${symbol} ${tf} loaded=${S.data.length}`);
      void loadOlderHistory();
    }, 700);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [toggles.rsi, chartQuery.data, symbol, tf, pageVisible]);

  // RSI pane chart mount (backlog R2/R4): created only while
  // expanded, destroyed on collapse/pick/off. Library handles
  // the 0-100 scale, axis labels, current-value pills, and
  // mouse-drag pan (range syncs back to the main chart);
  // wheel, touch pan/pinch/inspect are ours below so taps
  // there never draw and pinch tracks 1:1 like the main pane.
  useEffect(() => {
    if (!rsiExpanded) return;
    const el = rsiElRef.current;
    if (!el) return;
    const theme = S.theme;
    const chart = createChart(el, {
      // Crosshair date label carries the bar start like the
      // main pill (Tony Dec 25 2026 screenshot: library
      // default showed "26 Dec '26" only, losing weekday and
      // the 4h bar's PT start hour). S.tf read live so a TF
      // switch while expanded reformats correctly; daily/
      // weekly times arrive as ISO date strings.
      localization: {
        timeFormatter: (time: number | string) =>
          barLabel(
            typeof time === "string"
              ? Date.parse(`${time}T00:00:00Z`) / 1000
              : time,
            S.tf,
          ),
      },
      layout: {
        background: { color: "transparent" },
        textColor: hex(theme, "text"),
      },
      grid: {
        vertLines: { color: hex(theme, "grid") },
        horzLines: { visible: false },
      },
      rightPriceScale: {
        mode: PriceScaleMode.Normal,
        // Matched to the main price axis in paint() so bar
        // slots align with the measured main axis.
        minimumWidth: S.axisW,
        scaleMargins: { top: 0.08, bottom: 0.08 },
        // Autoscaled to the visible bars (provider below,
        // Tony Dec 24 2026: fixed 0-100 smushed the line);
        // axis drag must not rescale it by hand.
        autoScale: true,
      },
      crosshair: {
        // Normal, never Magnet (the library default): Magnet
        // snaps the horizontal line/label to the series
        // value at the cursor bar, which is exactly the
        // snap Tony asked to drop in this pane. Normal keeps
        // it at the free pointer/finger value paint pushes.
        mode: CrosshairMode.Normal,
        // Vertical line + date label on the RSI time axis.
        // Horizontal line + axis label at the free cursor
        // value while driven from this pane; paint flips
        // horzLine visible on origin change (free cursor),
        // main-pane cursor keeps label-only at the bar RSI.
        vertLine: {
          visible: true,
          labelVisible: true,
          color: "rgba(255,255,255,0.35)",
          style: LineStyle.Dashed,
          width: 1,
        },
        horzLine: {
          visible: false,
          labelVisible: true,
          color: "rgba(255,255,255,0.35)",
          style: LineStyle.Dashed,
          width: 1,
        },
      },
      trackingMode: { exitMode: TrackingModeExitMode.OnTouchEnd },
      handleScroll: {
        mouseWheel: false,
        pressedMouseMove: true,
        // Touch pan/pinch/inspect are ours (below); the
        // library must not fight them or track a ghost cursor.
        horzTouchDrag: false,
        vertTouchDrag: false,
      },
      handleScale: {
        mouseWheel: false,
        pinch: false,
        axisPressedMouseMove: false,
        axisDoubleClickReset: false,
      },
    });
    // Vertical autoscale (Tony Dec 24 2026): visible bars'
    // RSI/Avg range with padding, always spanning at least
    // the 20-80 guides plus a small margin so both guides
    // stay visible, expanding past a guide only when the
    // data does (rsi.ts). The line spreads as much as that
    // allows instead of smushing mid-pane on a fixed 0-100
    // axis. Axis labels and last-value pills stay true RSI
    // values; the provider re-runs on pan/zoom/tick like
    // any autoscale.
    const autoScale = {
      autoscaleInfoProvider: () => {
        const range =
          chart.timeScale().getVisibleLogicalRange() ??
          S.chart?.timeScale().getVisibleLogicalRange() ??
          null;
        return {
          priceRange: rsiVisibleScaleRange(
            S.rsiValues,
            S.toggles.rsiAvg ? S.rsiAvgValues : null,
            range?.from ?? 0,
            range?.to ?? S.rsiValues.length - 1,
          ),
        };
      },
    };
    const avgSeries = chart.addLineSeries({
      color: RSI_AVG_COLOR,
      lineWidth: 1,
      priceLineVisible: false,
      crosshairMarkerVisible: false,
      priceFormat: { type: "price", precision: 2, minMove: 0.01 },
      ...autoScale,
    });
    const series = chart.addLineSeries({
      color: RSI_COLOR,
      lineWidth: 1,
      priceLineVisible: false,
      crosshairMarkerVisible: true,
      crosshairMarkerRadius: 3,
      priceFormat: { type: "price", precision: 2, minMove: 0.01 },
      ...autoScale,
    });
    // Guides at their true values, no shading, normal
    // background (Tony Dec 24 2026): 20/80 grey dashed and
    // more visible (special), 50 transparent grey dashed.
    // 30/70 removed same day (Tony: "I don't care for the
    // 30/70"). The autoscale range always includes 20 and
    // 80, so both guides are always on-pane.
    for (const [guide, color] of [
      [20, "rgba(120,123,134,0.85)"],
      [50, "rgba(120,123,134,0.22)"],
      [80, "rgba(120,123,134,0.85)"],
    ] as [number, string][]) {
      series.createPriceLine({
        price: guide,
        color,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: false,
        title: "",
      });
    }
    const futureSeries = chart.addLineSeries({
      priceScaleId: "rsi-future",
      lastValueVisible: false,
      priceLineVisible: false,
      crosshairMarkerVisible: false,
    });
    S.rsiChart = chart;
    S.rsiSeries = series;
    S.rsiAvgSeries = avgSeries;
    S.rsiFutureSeries = futureSeries;
    S.rsiAxisW = Math.max(78, S.axisW);
    // Fresh chart has no crosshair: force paint to re-push
    // position + free/snap style instead of trusting the
    // previous mount's change-only keys.
    rsiCrosshairKeyRef.current = "";
    rsiCrosshairFreeRef.current = null;
    syncRsiSeries();
    const mainRange = S.chart?.timeScale().getVisibleLogicalRange();
    if (mainRange) syncRsiRange(mainRange);
    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      // Mouse-drag pan on the RSI pane drives the main chart
      // (backlog R4); echoes of main->RSI sync are guarded
      // and equal ranges never re-push (sync loop guard).
      if (!range || rsiSyncingRef.current || !S.chart) return;
      const mainRange = S.chart.timeScale().getVisibleLogicalRange();
      if (
        mainRange &&
        Math.abs(mainRange.from - range.from) < 1e-6 &&
        Math.abs(mainRange.to - range.to) < 1e-6
      )
        return;
      rsiSyncingRef.current = true;
      S.chart.timeScale().setVisibleLogicalRange(range);
      rsiSyncingRef.current = false;
      scheduleDraw();
    });
    chart.subscribeCrosshairMove((p) => {
      // Mouse hover in the RSI pane moves the shared cursor:
      // vertical line snapped to the bar center + OHLC +
      // legend read that bar in both panes (TV), vertical
      // position free at the pointer's own RSI value, no
      // snap to RSI/Avg (Tony Dec 24 2026). Touch/
      // programmatic sync never writes it: touch inspect is
      // ours below, paint sync is guarded.
      if (rsiSyncingRef.current || S.touchActive || S.touchCrosshairGuard)
        return;
      if (S.pricePick || S.drawAim) return;
      if (!p || !p.point) {
        // Left the pane: back to the sticky cursor (its
        // stored free value included) or the live bar, like
        // leaving the main pane.
        S.rsiCursorValue = null;
        if (S.mouseCursor) {
          S.mouseCursor = false;
          if (S.sticky) {
            S.hoverIdx = S.sticky.idx;
            showOhlc(S.data[S.sticky.idx] ?? null);
          } else {
            clearCursorToLive();
          }
          scheduleDraw();
        }
        return;
      }
      const paneW = Math.max(0, el.clientWidth - S.axisW);
      const frac = fractionalLogicalAt(Math.min(p.point.x, paneW));
      if (frac === null || S.data.length === 0) return;
      const idx = snapBarIdx(frac, S.data.length);
      const value = clampRsiCursorValue(series.coordinateToPrice(p.point.y));
      // Same bar + same free value as the last event (incl.
      // the echo of paint's setCrosshairPosition): nothing
      // to move, no repaint. Vertical-only moves repaint.
      if (
        S.mouseCursor &&
        S.hoverIdx === idx &&
        S.cursorY === null &&
        value !== null &&
        S.rsiCursorValue !== null &&
        Math.abs(S.rsiCursorValue - value) < 0.001
      )
        return;
      S.mouseCursor = true;
      S.rsiCursorValue = value;
      S.hoverIdx = idx;
      S.cursorX =
        p.point.x > paneW
          ? p.point.x
          : (xAtFractionalLogical(S.hoverIdx) ?? p.point.x);
      // Horizontal line belongs to the hovered pane: the
      // main pane shows vertical only while hovering RSI.
      S.cursorY = null;
      S.snapPrice = null;
      S.snapLabel = "";
      const row = S.data[S.hoverIdx];
      showOhlc(row ?? null);
      scheduleDraw();
    });
    // Touch on the RSI pane (backlog R4): one finger drags
    // time (both panes), pinch zooms 1:1, long-press inspect
    // cursor reads RSI/Avg at the finger bar, sticky-up drag
    // glides the cursor relative like the main pane, still
    // tap clears a sticky cursor and otherwise does nothing.
    // Taps there never place or select a drawing. Vertical
    // is free at the finger's RSI value, horizontal snaps
    // to the bar center (Tony Dec 24 2026 free cursor).
    const rt = rsiTouchRef.current;
    const clearRsiLp = () => {
      if (rt.lpTimer !== null) {
        window.clearTimeout(rt.lpTimer);
        rt.lpTimer = null;
      }
    };
    const rsiValueAtClientY = (clientY: number): number | null => {
      const rect = el.getBoundingClientRect();
      const y = Math.max(
        0,
        Math.min(el.clientHeight, clientY - rect.top),
      );
      return clampRsiCursorValue(series.coordinateToPrice(y));
    };
    const setRsiStickyCursor = (idx: number, rsiValue: number) => {
      const live = S.data[S.data.length - 1];
      S.sticky = {
        idx,
        logical: idx,
        time: epochAtBarIdx(S.dataEpochs, idx, TF_SECS[S.tf]),
        price: S.sticky?.price ?? live?.close ?? 0,
        snapLabel: "",
        snapPrice: null,
        rsiValue,
      };
      S.rsiCursorValue = null;
      S.hoverIdx = idx;
      S.cursorX = xAtFractionalLogical(idx);
      S.cursorY = S.series
        ? S.series.priceToCoordinate(S.sticky.price)
        : null;
      S.snapPrice = null;
      S.snapLabel = "";
      showOhlc(S.data[idx] ?? null);
      scheduleDraw();
    };
    const rsiCursorAtPoint = (clientX: number, clientY: number) => {
      const rect = el.getBoundingClientRect();
      const paneW = Math.max(0, el.clientWidth - S.axisW);
      const frac = fractionalLogicalAt(
        Math.min(clientX - rect.left, paneW),
      );
      if (frac === null || S.data.length === 0) return;
      const idx = snapBarIdx(frac, S.data.length);
      const value =
        rsiValueAtClientY(clientY) ?? S.sticky?.rsiValue ?? 50;
      setRsiStickyCursor(idx, value);
    };
    const onRsiPointerDown = (e: PointerEvent) => {
      if (e.pointerType !== "touch") return;
      debugLog("rsi-pointerdown", debugEventDetail(e));
      S.touchActive = true;
      S.touchCrosshairGuard = true;
      S.mouseCursor = false;
      lastTouchAtRef.current = Date.now();
      rt.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      noteTouchDown(e.pointerId, e.clientX, e.clientY);
      if (rt.pointers.size === 2) {
        clearRsiLp();
        const pts = [...rt.pointers.values()];
        const p0 = pts[0] as { x: number; y: number };
        const p1 = pts[1] as { x: number; y: number };
        const range = S.chart?.timeScale().getVisibleLogicalRange();
        const rect = el.getBoundingClientRect();
        if (range) {
          const midX = (p0.x + p1.x) / 2;
          const anchor =
            fractionalLogicalAt(midX - rect.left) ??
            (range.from + range.to) / 2;
          rt.pinch = pinchBegin(p0, p1, range, anchor);
          rt.mode = "pinch";
        }
        return;
      }
      if (rt.pointers.size > 2) return;
      rt.startX = e.clientX;
      rt.startY = e.clientY;
      rt.moved = false;
      rt.downAt = Date.now();
      rt.startRange =
        S.chart?.timeScale().getVisibleLogicalRange() ?? null;
      rt.mode = S.sticky ? "glide" : "pan";
      rt.startStickyIdx = S.sticky?.idx ?? 0;
      rt.startStickyRsiValue = S.sticky
        ? (S.sticky.rsiValue ?? S.rsiValues[S.sticky.idx] ?? null)
        : null;
      if (!S.sticky) {
        clearRsiLp();
        const { clientX, clientY } = e;
        rt.lpTimer = window.setTimeout(() => {
          rt.lpTimer = null;
          if (rt.mode !== "pan" || rt.moved || rt.pointers.size !== 1)
            return;
          rt.mode = "inspect";
          // Place at the finger's current point, not the
          // touch-down point it may have drifted from.
          const at = [...rt.pointers.values()][0] ?? {
            x: clientX,
            y: clientY,
          };
          debugLog(
            "rsi-longpress",
            `xy=${fmtDebugXY(at.x, at.y)}`,
          );
          rsiCursorAtPoint(at.x, at.y);
        }, LONG_PRESS_MS);
      }
    };
    const onRsiPointerMove = (e: PointerEvent) => {
      if (e.pointerType !== "touch" || !rt.pointers.has(e.pointerId))
        return;
      rt.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      lastTouchAtRef.current = Date.now();
      if (rt.mode === "pinch" && rt.pinch && S.chart) {
        const pts = [...rt.pointers.values()];
        if (pts.length < 2) return;
        const p0 = pts[0] as { x: number; y: number };
        const p1 = pts[1] as { x: number; y: number };
        const dist = Math.hypot(p1.x - p0.x, p1.y - p0.y);
        const midX = (p0.x + p1.x) / 2;
        const paneW = Math.max(1, el.clientWidth - S.axisW);
        const next = pinchRange(rt.pinch, dist, midX, paneW);
        if (!next) return;
        e.preventDefault();
        S.chart.timeScale().setVisibleLogicalRange(next);
        scheduleDraw();
        return;
      }
      if (
        !rt.moved &&
        Math.hypot(e.clientX - rt.startX, e.clientY - rt.startY) > 10
      ) {
        rt.moved = true;
        clearRsiLp();
        if (rt.mode === "glide") {
          // Resume exact like the main pane: origin resets
          // at the threshold crossing, so the cursor glides
          // from where it was left instead of teleporting by
          // the threshold distance on either axis.
          rt.startX = e.clientX;
          rt.startY = e.clientY;
          rt.startStickyIdx = S.sticky?.idx ?? rt.startStickyIdx;
        }
      }
      if (rt.mode === "inspect") {
        rsiCursorAtPoint(e.clientX, e.clientY);
        return;
      }
      if (rt.mode === "glide" && rt.moved) {
        const spacing = barSpacingPx() ?? 10;
        const idx = snapBarIdx(
          rt.startStickyIdx + (e.clientX - rt.startX) / spacing,
          S.data.length,
        );
        // Vertical glide relative from the value the cursor
        // showed at touch-down (stored free value, else the
        // bar's RSI, else the finger's own value), through
        // the pane's current pixels-per-RSI-unit so the
        // horizontal line tracks the finger 1:1 at any
        // autoscale.
        const y0 = series.priceToCoordinate(0);
        const y100 = series.priceToCoordinate(100);
        const pxPerUnit =
          y0 !== null && y100 !== null && y0 > y100
            ? (y0 - y100) / 100
            : el.clientHeight / 100;
        const base =
          rt.startStickyRsiValue ??
          rsiValueAtClientY(rt.startY) ??
          50;
        const value = glideRsiCursorValue(
          base,
          e.clientY - rt.startY,
          pxPerUnit,
        );
        setRsiStickyCursor(idx, value);
        return;
      }
      if (rt.mode === "pan" && rt.moved && rt.startRange && S.chart) {
        const spacing = barSpacingPx() ?? 10;
        const shift = -(e.clientX - rt.startX) / spacing;
        S.chart.timeScale().setVisibleLogicalRange({
          from: rt.startRange.from + shift,
          to: rt.startRange.to + shift,
        });
        scheduleDraw();
      }
    };
    const onRsiPointerUp = (e: PointerEvent) => {
      if (e.pointerType !== "touch") return;
      debugLog("rsi-pointerup", debugEventDetail(e));
      rt.pointers.delete(e.pointerId);
      noteTouchUp(e.pointerId);
      lastTouchAtRef.current = Date.now();
      S.touchCrosshairGuard = true;
      if (rt.pointers.size > 0) return;
      clearRsiLp();
      S.touchActive = false;
      const wasMode = rt.mode;
      rt.mode = "idle";
      rt.pinch = null;
      rt.startRange = null;
      // Still tap: clears a sticky cursor (main-pane rule),
      // otherwise nothing. Never a drawing tap.
      if (
        e.type === "pointerup" &&
        !rt.moved &&
        Date.now() - rt.downAt < LONG_PRESS_MS &&
        wasMode === "glide" &&
        S.sticky
      ) {
        dismissSticky();
        return;
      }
      scheduleDraw();
    };
    // Raw touch never reaches the library (its tracking mode
    // would replay a ghost crosshair); compat mouse after a
    // touch must not hover-place the cursor either.
    const blockRsiTouch = (e: TouchEvent) => {
      e.stopPropagation();
      if (e.type === "touchend" || e.type === "touchcancel")
        e.preventDefault();
    };
    const touchOpts = { capture: true, passive: false } as const;
    el.addEventListener("pointerdown", onRsiPointerDown, { capture: true });
    window.addEventListener("pointermove", onRsiPointerMove);
    window.addEventListener("pointerup", onRsiPointerUp);
    window.addEventListener("pointercancel", onRsiPointerUp);
    el.addEventListener("touchstart", blockRsiTouch, touchOpts);
    el.addEventListener("touchmove", blockRsiTouch, touchOpts);
    el.addEventListener("touchend", blockRsiTouch, touchOpts);
    el.addEventListener("touchcancel", blockRsiTouch, touchOpts);
    const ro = new ResizeObserver(() => {
      chart.resize(el.clientWidth, el.clientHeight);
      scheduleDraw();
    });
    ro.observe(el);
    const onWheel = (e: WheelEvent) => wheelZoom(e, el);
    el.addEventListener("wheel", onWheel, { passive: false, capture: true });
    scheduleDraw();
    return () => {
      el.removeEventListener("wheel", onWheel, { capture: true });
      el.removeEventListener("pointerdown", onRsiPointerDown, {
        capture: true,
      });
      window.removeEventListener("pointermove", onRsiPointerMove);
      window.removeEventListener("pointerup", onRsiPointerUp);
      window.removeEventListener("pointercancel", onRsiPointerUp);
      el.removeEventListener("touchstart", blockRsiTouch, touchOpts);
      el.removeEventListener("touchmove", blockRsiTouch, touchOpts);
      el.removeEventListener("touchend", blockRsiTouch, touchOpts);
      el.removeEventListener("touchcancel", blockRsiTouch, touchOpts);
      clearRsiLp();
      rt.pointers.clear();
      rt.mode = "idle";
      ro.disconnect();
      chart.remove();
      if (S.rsiChart === chart) {
        S.rsiChart = null;
        S.rsiSeries = null;
        S.rsiAvgSeries = null;
        S.rsiFutureSeries = null;
        S.rsiAxisW = 0;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rsiExpanded]);

  return rsiExpanded;
}

// The expanded pane, the collapsed strip, or nothing.
export function RsiPane({
  pane,
  rsiExpanded,
  picking,
  toggles,
  symbol,
  tf,
  chartLayerFadeStyle,
}: {
  pane: RsiPaneState;
  rsiExpanded: boolean;
  picking: boolean;
  toggles: RsiToggles;
  symbol: string;
  tf: Timeframe;
  chartLayerFadeStyle: CSSProperties | undefined;
}) {
  const {
    rsiCollapsed,
    toggleRsiCollapsed,
    rsiElRef,
    rsiLegendRef,
    rsiLegendValueRef,
    rsiLegendAvgRef,
    rsiStripValueRef,
    rsiStripAvgRef,
    rsiReadoutRef,
  } = pane;
  return rsiExpanded ? (
    <div
      className="relative shrink-0 border-t border-[#1e222d] bg-[#05070a]"
      style={{ flexBasis: "25%", minHeight: 84 }}
    >
      <div
        ref={rsiElRef}
        className="absolute inset-0 cursor-crosshair touch-none select-none [-webkit-touch-callout:none]"
        style={chartLayerFadeStyle}
        role="img"
        aria-label={`${symbol} ${tf} RSI 14 pane${toggles.rsiAvg ? " with 14-period average" : ""}`}
      />
      <div className="pointer-events-none absolute left-1 top-1 z-[6] flex items-center gap-1.5 text-[12px] leading-none">
        <button
          type="button"
          aria-label="Collapse RSI pane"
          title="Collapse RSI pane"
          onClick={toggleRsiCollapsed}
          className="pointer-events-auto flex h-6 w-6 min-h-0 items-center justify-center rounded text-[#787b86] transition-colors hover:bg-[#1e222d] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
        >
          <svg width="12" height="12" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M5 9l7 7 7-7" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
        {/* Cursor legend only: hidden at rest, paint
            shows it while the cursor is up. */}
        <span
          ref={rsiLegendRef}
          className="hidden items-center gap-1.5"
        >
          <span className="font-semibold text-white">RSI 14</span>
          <span
            ref={rsiLegendValueRef}
            className="tabular-nums text-white"
          >
            {formatRsi(rsiReadoutRef.current.rsi)}
          </span>
          {toggles.rsiAvg && (
            <>
              <span style={{ color: RSI_AVG_COLOR }}>Avg</span>
              <span
                ref={rsiLegendAvgRef}
                className="tabular-nums"
                style={{ color: RSI_AVG_COLOR }}
              >
                {formatRsi(rsiReadoutRef.current.avg)}
              </span>
            </>
          )}
        </span>
      </div>
    </div>
  ) : toggles.rsi && rsiCollapsed && !picking ? (
    <button
      type="button"
      aria-label="Expand RSI pane"
      title="Expand RSI pane"
      onClick={toggleRsiCollapsed}
      className="flex h-[30px] min-h-0 shrink-0 items-center gap-2 border-t border-[#1e222d] bg-[#0b0e14] px-2 text-left text-[12px] leading-none transition-colors hover:bg-[#131722] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
    >
      <svg width="12" height="12" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#787b86]">
        <path d="M5 15l7-7 7 7" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <span className="font-semibold text-white">RSI 14</span>
      <span ref={rsiStripValueRef} className="tabular-nums text-white">
        {formatRsi(rsiReadoutRef.current.rsi)}
      </span>
      {toggles.rsiAvg && (
        <>
          <span style={{ color: RSI_AVG_COLOR }}>Avg</span>
          <span
            ref={rsiStripAvgRef}
            className="tabular-nums"
            style={{ color: RSI_AVG_COLOR }}
          >
            {formatRsi(rsiReadoutRef.current.avg)}
          </span>
        </>
      )}
    </button>
  ) : null;
}
