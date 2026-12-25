// The on-screen debug log (Epic 6.2, moved out of App.tsx
// unchanged): the master gate, buffer/throttle/gesture-record
// state, recording functions, Copy/Clear/toggle, and the pill +
// panel JSX. Pure formatting and capping stay in debuglog.ts.
// App.tsx keeps what reads its chart store: debugSnapshot() (passed
// in here, stamped on every line) and debugGestureSignature().
// Logging only, never behavior.
import { useEffect, useRef, useState, type RefObject } from "react";
import { DEBUG_LOG_ENABLED } from "./config";
import {
  appendDebugLine,
  fmtDebugClock,
  fmtDebugGestureSummary,
  fmtDebugNum,
  fmtDebugXY,
  moveDebugGesture,
  resolveDebugLogEnabled,
  shouldLogThrottled,
  startDebugGesture,
  type DebugGesture,
} from "./debuglog";

// Debug log master gate (config.ts DEBUG_LOG_ENABLED, or
// ?debug=1 / ?pickdebug=1 for one load): resolved once at
// load. False hides the pill/panel and stops all recording.
export const DEBUG_LOG_ACTIVE = resolveDebugLogEnabled(
  DEBUG_LOG_ENABLED,
  typeof window === "undefined" ? "" : window.location.search,
);

// Reads: the snapshot text, symbol/tf (session/toggle/clear/copy
// lines), and the two chart elements (relative xy, pointer
// capture). Changes nothing outside its own state, the
// chart-debug-log localStorage key, and the clipboard.
export function useDebugLog({
  debugSnapshot,
  getSymbol,
  getTf,
  chartElRef,
  chartWrapRef,
}: {
  debugSnapshot: () => string;
  getSymbol: () => string;
  getTf: () => string;
  chartElRef: RefObject<HTMLDivElement | null>;
  chartWrapRef: RefObject<HTMLDivElement | null>;
}) {
  // On-screen debug log (Tony Dec 19 2026): toggleable panel
  // over the chart logging cursor gestures / events / state /
  // coords, readable in a screen recording, with Copy/Clear.
  // The buffer records even while hidden (capped 3000, touch/
  // drag streams unthrottled) so turning it on after a glitch
  // still shows what just happened; panel renders the buffer.
  // ?debug=1 (or the old ?pickdebug=1) starts on; the toggle
  // persists in localStorage. Logging only, never behavior.
  // Behind DEBUG_LOG_ENABLED (config.ts): flag off and no
  // ?debug=1 means no pill/panel/recording at all.
  const [debugOn, setDebugOn] = useState(() => {
    if (!DEBUG_LOG_ACTIVE || typeof window === "undefined") return false;
    const q = new URLSearchParams(window.location.search);
    if (q.get("debug") === "1" || q.get("pickdebug") === "1") return true;
    try {
      return window.localStorage.getItem("chart-debug-log") === "1";
    } catch {
      return false;
    }
  });
  const debugOnRef = useRef(debugOn);
  debugOnRef.current = debugOn;
  const [debugLines, setDebugLines] = useState<string[]>([]);
  const [debugCount, setDebugCount] = useState(0);
  const [debugCopyStatus, setDebugCopyStatus] = useState("");
  const debugBufferRef = useRef<string[]>([]);
  const debugSeqRef = useRef(0);
  const debugThrottleRef = useRef<Map<string, number>>(new Map());
  const debugSuppressedRef = useRef<Map<string, number>>(new Map());
  const debugLastLineAtRef = useRef(0);
  const debugRenderRafRef = useRef(0);
  // Every pointer down->up, for the release summary (held ms,
  // kind, travel/path): chart, context bar, second finger,
  // mouse alike, including taps the app itself ignores.
  const debugGesturesRef = useRef<Map<number, DebugGesture>>(new Map());
  const debugPanelRef = useRef<HTMLDivElement | null>(null);

  // Panel re-render coalesced per animation frame: at full
  // rate a drag produces 100+ lines/s, and re-rendering 100
  // lines per event would jank the very gesture being
  // diagnosed. The buffer (and Copy) always has every line;
  // the panel shows the last 100, at most one frame behind.
  function flushDebugPanel() {
    if (!debugOnRef.current) return;
    setDebugLines(debugBufferRef.current.slice(-100));
    setDebugCount(debugBufferRef.current.length);
  }
  function scheduleDebugPanel() {
    if (!debugOnRef.current || debugRenderRafRef.current) return;
    debugRenderRafRef.current = requestAnimationFrame(() => {
      debugRenderRafRef.current = 0;
      flushDebugPanel();
    });
  }
  function debugLog(event: string, detail = "") {
    if (!DEBUG_LOG_ACTIVE) return;
    try {
      debugSeqRef.current += 1;
      const now = Date.now();
      const delta =
        debugLastLineAtRef.current > 0
          ? ` +${now - debugLastLineAtRef.current}ms`
          : "";
      debugLastLineAtRef.current = now;
      const line = `${fmtDebugClock(new Date(now))}${delta} #${debugSeqRef.current} ${event}${detail ? ` ${detail}` : ""} ${debugSnapshot()}`;
      debugBufferRef.current = appendDebugLine(debugBufferRef.current, line);
      scheduleDebugPanel();
    } catch {
      /* logging must never break a gesture */
    }
  }
  // Throttled variant for mouse-hover-class streams only
  // (hover moves, normal crosshair, visible range, window
  // scroll): at most one line per interval per key, and the
  // next line reports how many were suppressed, so nothing is
  // silently sampled out. Touch/drag/pick/raw-touch streams
  // never come through here; they log every event.
  function debugLogThrottled(key: string, event: string, detail = "", ms = 120) {
    if (!DEBUG_LOG_ACTIVE) return false;
    const now = Date.now();
    if (!shouldLogThrottled(debugThrottleRef.current.get(key), now, ms)) {
      debugSuppressedRef.current.set(
        key,
        (debugSuppressedRef.current.get(key) ?? 0) + 1,
      );
      return false;
    }
    debugThrottleRef.current.set(key, now);
    const suppressed = debugSuppressedRef.current.get(key) ?? 0;
    debugSuppressedRef.current.set(key, 0);
    debugLog(event, suppressed > 0 ? `${detail} supp=${suppressed}` : detail);
    return true;
  }
  function debugEventDetail(e: PointerEvent): string {
    // Callers build this detail before debugLog runs, so gate
    // here too: flag off must not pay the layout read per event.
    if (!DEBUG_LOG_ACTIVE) return "";
    const rect = chartElRef.current?.getBoundingClientRect();
    const rel = rect
      ? fmtDebugXY(e.clientX - rect.left, e.clientY - rect.top)
      : "-";
    // Held-so-far + delta from touch-down for this finger,
    // from the debug tracker (covers pick/second-finger/
    // context-bar pointers downRef never sees).
    const g = debugGesturesRef.current.get(e.pointerId);
    const held = g
      ? ` held=${Date.now() - g.startAt}ms d=${fmtDebugXY(e.clientX - g.startX, e.clientY - g.startY)} maxd=${fmtDebugNum(Math.max(g.maxDist, Math.hypot(e.clientX - g.startX, e.clientY - g.startY)), 0)}`
      : "";
    const mods = `${e.shiftKey ? "S" : ""}${e.ctrlKey ? "C" : ""}${e.altKey ? "A" : ""}${e.metaKey ? "M" : ""}`;
    let capture = "";
    try {
      capture = chartWrapRef.current?.hasPointerCapture(e.pointerId)
        ? " cap=1"
        : "";
    } catch {
      capture = "";
    }
    // Sub-frame finger locations the browser coalesced into
    // this move (where supported): the full drag path, not
    // just the frame-rate samples.
    let coalesced = "";
    try {
      const pts =
        typeof e.getCoalescedEvents === "function"
          ? e.getCoalescedEvents()
          : [];
      if (pts.length > 1)
        coalesced = ` coal=${pts.length}[${pts.map((c) => fmtDebugXY(c.clientX, c.clientY)).join(" ")}]`;
    } catch {
      coalesced = "";
    }
    return `id=${e.pointerId} ${e.pointerType}${e.isPrimary ? "" : " nonprimary"} xy=${fmtDebugXY(e.clientX, e.clientY)} rel=${rel}${held} btn=${e.button} btns=${e.buttons} prs=${fmtDebugNum(e.pressure, 2)} sz=${fmtDebugNum(e.width, 0)}x${fmtDebugNum(e.height, 0)}${mods ? ` mods=${mods}` : ""}${capture}${coalesced}`;
  }
  // Debug-only per-pointer tracking for the release summary.
  // Started on every pointerdown (chart or outside), updated
  // on every move, summarized + dropped on up/cancel.
  function debugGestureStart(e: PointerEvent) {
    if (!DEBUG_LOG_ACTIVE) return;
    debugGesturesRef.current.set(
      e.pointerId,
      startDebugGesture(
        e.pointerId,
        e.pointerType,
        e.clientX,
        e.clientY,
        Date.now(),
      ),
    );
  }
  function debugGestureMove(e: PointerEvent) {
    if (!DEBUG_LOG_ACTIVE) return;
    const g = debugGesturesRef.current.get(e.pointerId);
    if (g)
      debugGesturesRef.current.set(
        e.pointerId,
        moveDebugGesture(g, e.clientX, e.clientY, Date.now()),
      );
  }
  function debugGestureEnd(e: PointerEvent) {
    if (!DEBUG_LOG_ACTIVE) return;
    const g = debugGesturesRef.current.get(e.pointerId);
    if (!g) {
      debugLog(
        "gesture-summary",
        `id=${e.pointerId} ${e.pointerType} untracked xy=${fmtDebugXY(e.clientX, e.clientY)}`,
      );
      return;
    }
    debugGesturesRef.current.delete(e.pointerId);
    debugLog(
      "gesture-summary",
      `${fmtDebugGestureSummary(g, e.clientX, e.clientY, Date.now())} end=${e.type}`,
    );
  }
  function toggleDebugLog(on: boolean) {
    debugOnRef.current = on;
    setDebugOn(on);
    setDebugCopyStatus("");
    try {
      window.localStorage.setItem("chart-debug-log", on ? "1" : "0");
    } catch {
      /* persistence is best-effort */
    }
    debugLog(on ? "debug-on" : "debug-off", `${getSymbol()} ${getTf()} view=${window.innerWidth}x${window.innerHeight} dpr=${window.devicePixelRatio} buffered=${debugBufferRef.current.length}`);
    flushDebugPanel();
  }
  function clearDebugLog() {
    debugBufferRef.current = [];
    debugThrottleRef.current.clear();
    debugSuppressedRef.current.clear();
    debugLastLineAtRef.current = 0;
    setDebugCopyStatus("");
    // In-flight gesture records survive the clear, so a finger
    // already down still gets its full duration summary.
    debugLog("debug-clear", `${getSymbol()} ${getTf()} view=${window.innerWidth}x${window.innerHeight} dpr=${window.devicePixelRatio}`);
    flushDebugPanel();
  }
  async function copyDebugLog() {
    const text = [
      `Chart debug log ${getSymbol()} ${getTf()} ${new Date().toISOString()} view=${window.innerWidth}x${window.innerHeight} dpr=${window.devicePixelRatio} lines=${debugBufferRef.current.length} ua=${navigator.userAgent}`,
      ...debugBufferRef.current,
    ].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setDebugCopyStatus(`Copied ${debugBufferRef.current.length} lines`);
      debugLog("debug-copy", `lines=${debugBufferRef.current.length}`);
    } catch {
      // Clipboard can be blocked in the iframe; fall back to a
      // temporary textarea + execCommand, else say so plainly.
      try {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand("copy");
        ta.remove();
        setDebugCopyStatus(
          ok
            ? `Copied ${debugBufferRef.current.length} lines`
            : "Copy blocked here; screen-record the panel instead",
        );
        debugLog("debug-copy-fallback", `ok=${ok ? 1 : 0} lines=${debugBufferRef.current.length}`);
      } catch {
        setDebugCopyStatus("Copy blocked here; screen-record the panel instead");
        debugLog("debug-copy-failed");
      }
    }
    flushDebugPanel();
  }
  // Keep the newest line in view while recording.
  useEffect(() => {
    const el = debugPanelRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [debugLines, debugOn]);
  useEffect(() => {
    debugLog(
      "session-start",
      `${getSymbol()} ${getTf()} view=${window.innerWidth}x${window.innerHeight} dpr=${window.devicePixelRatio} debug=${debugOnRef.current ? 1 : 0} ua=${navigator.userAgent}`,
    );
    flushDebugPanel();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return {
    debugLog,
    debugLogThrottled,
    debugEventDetail,
    debugGestureStart,
    debugGestureMove,
    debugGestureEnd,
    debugGesturesRef,
    debugOn,
    toggleDebugLog,
    // Everything <DebugPanel> renders besides App's own props.
    view: {
      debugOn,
      debugLines,
      debugCount,
      debugCopyStatus,
      debugPanelRef,
      copyDebugLog,
      clearDebugLog,
      toggleDebugLog,
    },
  };
}

type DebugLogState = ReturnType<typeof useDebugLog>;

export function DebugPanel({
  symbol,
  tf,
  isMobile,
  debugOn,
  debugLines,
  debugCount,
  debugCopyStatus,
  debugPanelRef,
  copyDebugLog,
  clearDebugLog,
  toggleDebugLog,
}: DebugLogState["view"] & {
  symbol: string;
  tf: string;
  isMobile: boolean;
}) {
  return !DEBUG_LOG_ACTIVE ? null : debugOn ? (
    <div
      className="pointer-events-none absolute top-2 z-[90] w-[min(94vw,460px)] rounded-lg border border-[#2a2e39] bg-black/85 shadow-2xl"
      style={{ left: isMobile ? 8 : 56 }}
    >
      <div className="flex flex-nowrap items-center gap-1.5 px-2 pt-1.5">
        <span className="mr-auto min-w-0 truncate whitespace-nowrap font-mono text-[12px] font-bold leading-none text-[#00e676]">
          DEBUG {symbol} {tf} ·{debugCount}
        </span>
        <button
          type="button"
          aria-label="Copy debug log"
          onClick={copyDebugLog}
          className="pointer-events-auto min-h-9 shrink-0 whitespace-nowrap rounded bg-[#2a2e39] px-2.5 text-[12px] font-bold leading-none text-white"
        >
          Copy
        </button>
        <button
          type="button"
          aria-label="Clear debug log"
          onClick={clearDebugLog}
          className="pointer-events-auto min-h-9 shrink-0 whitespace-nowrap rounded bg-[#2a2e39] px-2.5 text-[12px] font-bold leading-none text-white"
        >
          Clear
        </button>
        <button
          type="button"
          aria-label="Hide debug log"
          aria-pressed={true}
          onClick={() => toggleDebugLog(false)}
          className="pointer-events-auto min-h-9 shrink-0 whitespace-nowrap rounded bg-[#00e676] px-2.5 text-[12px] font-bold leading-none text-[#05070a]"
        >
          Hide
        </button>
      </div>
      {debugCopyStatus && (
        <div role="status" className="px-2 pt-1 text-[11px] leading-none text-[#ffb74d]">
          {debugCopyStatus}
        </div>
      )}
      <div
        ref={debugPanelRef}
        role="log"
        aria-label="Debug log"
        className="max-h-[42dvh] overflow-y-auto px-2 pb-2 pt-1 font-mono text-[12.5px] leading-[1.45] text-[#e8eaed]"
      >
        {debugLines.length === 0 ? (
          <div className="opacity-70">
            No events yet. Clear, then one gesture: tap, hold, drag, pinch. Copy right after.
          </div>
        ) : (
          debugLines.map((line, i) => (
            <div key={`${i}-${line.slice(0, 24)}`} className="[overflow-wrap:anywhere]">
              {line}
            </div>
          ))
        )}
      </div>
    </div>
  ) : (
    <button
      type="button"
      aria-label="Show debug log"
      aria-pressed={false}
      title="Show debug log"
      onClick={() => toggleDebugLog(true)}
      className="absolute top-2 z-[90] min-h-9 rounded-full border border-[#2a2e39] bg-black/60 px-2.5 font-mono text-[11px] font-bold leading-none text-[#787b86]"
      style={{ left: isMobile ? 8 : 56 }}
    >
      Debug
    </button>
  );
}
