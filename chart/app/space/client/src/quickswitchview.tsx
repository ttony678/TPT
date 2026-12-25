// Slide-to-pick quick switch, React side (Epic 3.3, moved out of
// App.tsx unchanged): gesture state, the button handlers, the
// column, and the one-time hint pill. Pure rules and thresholds
// stay in quickswitch.ts. App.tsx keeps the two buttons, the
// guard inputs (picking, drawing, chart fingers), and the actual
// switches (chooseTf/chooseSymbol/search), passed in as options.
//
// Two hooks instead of one, because effects register in call
// order and App calls each where its code used to sit:
//   useQuickSwitch           state, hint timeout, handlers
//   useQuickSwitchInterrupt  second finger / hidden / resize
//
// Handlers are recreated every render on purpose, closing over
// that render's options; the 40ms timer keeps the options of the
// render the press started in. Do not memoize them.
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import {
  QS_ROW_H,
  qsDown,
  qsInterrupt,
  qsMove,
  qsTick,
  qsTickerRows,
  qsUp,
  type QsG,
  type QsGeom,
  type QsGuard,
} from "./quickswitch";

// Same values as the server's tfSchema (shapes.ts).
export type QsTimeframe = "30m" | "1h" | "4h" | "1d" | "1w";
export type QsKind = "tf" | "ticker";

export interface QsView {
  kind: QsKind;
  geom: QsGeom;
  highlight: number | null;
  rows: { label: string; current: boolean; all: boolean }[];
}

export interface QuickSwitchOptions {
  favorites: string[];
  symbol: string;
  tf: QsTimeframe;
  timeframes: QsTimeframe[]; // bottom-to-top, index 0 nearest the thumb
  isMobile: boolean;
  guard: () => QsGuard; // read at pointerdown
  onChooseSymbol: (symbol: string) => void;
  onChooseTf: (tf: QsTimeframe) => void;
  onAllTickers: () => void;
  onOpened: () => void;
  onNoticeDrawing: () => void;
  prefetch: (symbol: string, tf: QsTimeframe) => void;
  debugLog: (event: string, detail?: string) => void;
}

export function useQuickSwitch({
  favorites,
  symbol,
  tf,
  timeframes,
  isMobile,
  guard: readGuard,
  onChooseSymbol,
  onChooseTf,
  onAllTickers,
  onOpened,
  onNoticeDrawing,
  prefetch,
  debugLog,
}: QuickSwitchOptions) {
  // Slide-to-pick (quickswitch.ts, Q2 timeframe + Q3
  // ticker): machine in a ref (gesture-rate), view state
  // only while the column is open. Suppress-click swallows
  // the release click after a slide/cancel, on the button
  // the slide started on, so the tap menu/search never
  // opens under it. Rows snapshot at pointerdown,
  // bottom-to-top (index 0 nearest the thumb).
  const qsRef = useRef<QsG>({ k: "idle" });
  const qsKindRef = useRef<QsKind>("tf");
  const qsRowsRef = useRef<QsView["rows"]>([]);
  const qsGeomRef = useRef<QsGeom | null>(null);
  const qsPosRef = useRef({ x: 0, y: 0 });
  const qsTimerRef = useRef<number | null>(null);
  const qsSuppressClickRef = useRef<QsKind | null>(null);
  const [qsView, setQsView] = useState<QsView | null>(null);
  // Q4 hint: up-chevrons on both mobile buttons always;
  // the "Hold and slide up" pill once, until the first
  // slide opens or it has been shown for a few seconds.
  const [qsHint, setQsHint] = useState(() => {
    try {
      return localStorage.getItem("chart.qsHintSeen") !== "1";
    } catch {
      return true;
    }
  });
  const dismissQsHint = () => {
    setQsHint((v) => {
      if (v) {
        try {
          localStorage.setItem("chart.qsHintSeen", "1");
        } catch {
          /* private mode: hint just shows again next open */
        }
      }
      return false;
    });
  };
  useEffect(() => {
    if (!qsHint || !isMobile) return;
    const id = window.setTimeout(dismissQsHint, 8000);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qsHint, isMobile]);

  // Slide-to-pick handlers (quickswitch.ts Q2 timeframe,
  // Q3 ticker). Touch on the mobile ticker/timeframe
  // buttons only; desktop and mouse never enter the
  // machine, normal tap falls through to onClick. Switch
  // happens once, on release, via chooseTf/chooseSymbol
  // (All tickers opens search); keep/cancel never call
  // them, so cursor, selection, zoom, and undo survive
  // untouched. Resting 150ms on a row preloads it.
  function qsStopTimer() {
    if (qsTimerRef.current !== null) {
      window.clearInterval(qsTimerRef.current);
      qsTimerRef.current = null;
    }
  }
  function qsSyncView() {
    const g = qsRef.current;
    const geom = qsGeomRef.current;
    if (g.k === "open" && geom)
      setQsView({
        kind: qsKindRef.current,
        geom,
        highlight: g.highlight,
        rows: qsRowsRef.current,
      });
    else setQsView(null);
  }
  function qsOpened(how: string) {
    onOpened();
    dismissQsHint();
    debugLog("qs-open", `${qsKindRef.current}:${how}`);
    qsSyncView();
  }
  function qsApplyTick() {
    const geom = qsGeomRef.current;
    if (!geom) return;
    const r = qsTick(qsRef.current, {
      now: performance.now(),
      x: qsPosRef.current.x,
      y: qsPosRef.current.y,
      geom,
    });
    qsRef.current = r.g;
    if (r.effect === "open") {
      qsOpened("hold");
    } else if (r.effect === "rest" && r.g.k === "open" && r.g.highlight !== null) {
      if (qsKindRef.current === "tf") {
        const row = timeframes[r.g.highlight];
        if (row) prefetch(symbol, row);
      } else {
        const row = qsTickerRows(favorites)[r.g.highlight];
        if (row?.symbol) prefetch(row.symbol, tf);
      }
    } else if (r.effect === "notice-drawing") {
      onNoticeDrawing();
    }
  }
  function qsInterruptNow(reason: string) {
    const r = qsInterrupt(qsRef.current);
    if (r.effect !== "cancel") return;
    qsRef.current = r.g;
    if (r.suppressClick) qsSuppressClickRef.current = qsKindRef.current;
    qsStopTimer();
    setQsView(null);
    debugLog("qs-cancel", reason);
  }
  function onQsDown(
    e: ReactPointerEvent<HTMLButtonElement>,
    kind: QsKind,
  ) {
    if (e.pointerType !== "touch") return;
    if (qsSuppressClickRef.current === kind)
      qsSuppressClickRef.current = null;
    const guard = readGuard();
    qsKindRef.current = kind;
    qsRowsRef.current =
      kind === "tf"
        ? timeframes.map((t) => ({ label: t, current: t === tf, all: false }))
        : qsTickerRows(favorites).map((r) => ({
            label: r.label,
            current: r.symbol === symbol,
            all: r.symbol === null,
          }));
    const rect = e.currentTarget.getBoundingClientRect();
    const left = Math.max(4, rect.left - 8);
    qsGeomRef.current = {
      left,
      right:
        left +
        (kind === "tf"
          ? Math.max(84, rect.width + 16)
          : Math.max(132, rect.width + 16)),
      bottom: rect.top - 8,
      rowH: QS_ROW_H,
      count: qsRowsRef.current.length,
    };
    qsPosRef.current = { x: e.clientX, y: e.clientY };
    const r = qsDown(qsRef.current, {
      id: e.pointerId,
      touch: true,
      x: e.clientX,
      y: e.clientY,
      now: performance.now(),
      guard,
    });
    qsRef.current = r.g;
    if (r.effect === "ignore") return;
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      /* capture is best-effort; window up still lands */
    }
    qsStopTimer();
    qsTimerRef.current = window.setInterval(qsApplyTick, 40);
    debugLog("qs-down", `${kind} guard=${guard}`);
  }
  function onQsMove(e: ReactPointerEvent<HTMLButtonElement>) {
    const geom = qsGeomRef.current;
    if (!geom || qsRef.current.k === "idle") return;
    qsPosRef.current = { x: e.clientX, y: e.clientY };
    const r = qsMove(qsRef.current, {
      id: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      now: performance.now(),
      geom,
    });
    qsRef.current = r.g;
    if (r.effect === "open") {
      qsOpened("slide");
    } else if (r.effect === "highlight") {
      qsSyncView();
    } else if (r.effect === "notice-drawing") {
      onNoticeDrawing();
    }
  }
  function onQsUp(
    e: ReactPointerEvent<HTMLButtonElement>,
    lost: boolean,
  ) {
    const geom = qsGeomRef.current;
    if (!geom || qsRef.current.k === "idle") return;
    const kind = qsKindRef.current;
    const r = qsUp(qsRef.current, {
      id: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      geom,
      current:
        kind === "tf"
          ? timeframes.indexOf(tf)
          : favorites.indexOf(symbol),
      lost,
    });
    if (r.effect === "ignore") return;
    qsRef.current = r.g;
    if (r.suppressClick) qsSuppressClickRef.current = kind;
    qsStopTimer();
    setQsView(null);
    debugLog(
      "qs-up",
      `${kind}:${r.effect}${r.index !== null ? `:${qsRowsRef.current[r.index]?.label ?? r.index}` : ""}`,
    );
    if (r.effect === "choose" && r.index !== null) {
      if (kind === "tf") {
        const next = timeframes[r.index];
        if (next) onChooseTf(next);
      } else {
        const row = qsTickerRows(favorites)[r.index];
        if (row?.symbol) {
          onChooseSymbol(row.symbol);
        } else if (row) {
          // All tickers: the existing search, as a tap opens.
          onAllTickers();
        }
      }
    }
  }
  // The release click after a slide/cancel: true exactly once,
  // on the button the slide started on.
  function consumeSuppressClick(kind: QsKind): boolean {
    if (qsSuppressClickRef.current === kind) {
      qsSuppressClickRef.current = null;
      return true;
    }
    return false;
  }

  return {
    view: qsView,
    hint: qsHint,
    onDown: onQsDown,
    onMove: onQsMove,
    onUp: onQsUp,
    consumeSuppressClick,
    interrupt: qsInterruptNow,
    qsRef, // for useQuickSwitchInterrupt
  };
}

export function useQuickSwitchInterrupt({
  qsRef,
  interrupt,
}: Pick<ReturnType<typeof useQuickSwitch>, "qsRef" | "interrupt">) {
  // Second finger anywhere, app hidden, rotation: cancel.
  // Registered once; refs only, so no stale closures.
  useEffect(() => {
    const onDown = (e: PointerEvent) => {
      const g = qsRef.current;
      if (g.k !== "idle" && "id" in g && e.pointerId !== g.id)
        interrupt("second-finger");
    };
    const onHidden = () => {
      if (document.visibilityState === "hidden") interrupt("hidden");
    };
    const onResize = () => interrupt("resize");
    window.addEventListener("pointerdown", onDown, { capture: true });
    document.addEventListener("visibilitychange", onHidden);
    window.addEventListener("pagehide", onResize);
    window.addEventListener("resize", onResize);
    window.addEventListener("orientationchange", onResize);
    return () => {
      window.removeEventListener("pointerdown", onDown, { capture: true });
      document.removeEventListener("visibilitychange", onHidden);
      window.removeEventListener("pagehide", onResize);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("orientationchange", onResize);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
}

// Slide-to-pick column (Q2/Q3): rows bottom-to-top
// in qsView.rows, rendered top-first. Highlighted
// row named large beside the column so the thumb
// never hides it.
export function QuickSwitchColumn({ view: qsView }: { view: QsView }) {
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed z-[40] select-none"
      style={{
        left: qsView.geom.left,
        bottom: `calc(100dvh - ${qsView.geom.bottom}px)`,
        width: qsView.geom.right - qsView.geom.left,
      }}
    >
      <div className="overflow-hidden rounded-2xl border border-[#2a2e39] bg-[#131722]/95 shadow-2xl">
        {[...qsView.rows].reverse().map((row, i) => {
          const idx = qsView.rows.length - 1 - i;
          const hot = qsView.highlight === idx;
          return (
            <div
              key={`${idx}-${row.label}`}
              className={`flex items-center justify-between px-3 text-[15px] leading-none ${
                hot
                  ? "bg-[#00e676]/20 font-bold text-white"
                  : row.current
                    ? "font-bold text-[#00e676]"
                    : row.all
                      ? "text-[#9aa0aa]"
                      : "text-[#d1d4dc]"
              }`}
              style={{ height: QS_ROW_H }}
            >
              <span className="flex items-center gap-1.5">
                {row.all && (
                  <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0">
                    <circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" strokeWidth="2.4" />
                    <path d="M16.5 16.5L21 21" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
                  </svg>
                )}
                {row.label}
              </span>
              {row.current && <span aria-hidden="true">✓</span>}
            </div>
          );
        })}
      </div>
      {qsView.highlight !== null && qsView.rows[qsView.highlight] && (
        <div
          className={`absolute left-full ml-3 whitespace-nowrap font-bold leading-none text-white ${
            (qsView.rows[qsView.highlight]?.label.length ?? 0) > 4
              ? "text-3xl"
              : "text-4xl"
          }`}
          style={{
            bottom:
              qsView.highlight * QS_ROW_H + QS_ROW_H / 2 - 18,
            textShadow: "0 2px 12px rgba(0,0,0,0.9)",
          }}
        >
          {qsView.rows[qsView.highlight]?.label}
        </div>
      )}
    </div>
  );
}

// Q4 one-time hint pill: above the bar, never
// intercepts touches, gone after the first slide
// opens (or a few seconds shown).
export function QuickSwitchHint() {
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed left-2 bottom-safe-offset-16 z-[30] flex select-none items-center gap-1.5 rounded-full border border-[#2a2e39] bg-[#131722]/95 px-3 py-1.5 text-[13px] font-semibold text-[#d1d4dc] shadow-2xl"
    >
      <svg width="10" height="10" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#00e676]">
        <path d="M5 15l7-7 7 7" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      Hold and slide up
    </div>
  );
}
