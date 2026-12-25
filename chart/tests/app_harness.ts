// Runs pieces of the real chart client without a browser, React,
// or network. App.tsx is one component, so its helpers are cut out
// by name, transpiled as written, and run against a stub store.
//
//   const { wheelZoom } = loadFns(["wheelZoom", ...], { S, ... });
//
// Anything the code reads that is neither a client module export
// nor stubbed here throws by name: a test can fail on a missing
// stub, never pass because of one. React setters are the exception;
// undeclared setX(...) calls are recorded in `calls`.
import { readFileSync } from "node:fs";
import * as axislabels from "../app/space/client/src/axislabels";
import * as cursor from "../app/space/client/src/cursor";
import * as debuglog from "../app/space/client/src/debuglog";
import * as drawaim from "../app/space/client/src/drawaim";
import * as history from "../app/space/client/src/history";
import * as live from "../app/space/client/src/live";
import * as manage from "../app/space/client/src/manage";
import * as paintcursor from "../app/space/client/src/paint-cursor";
import * as paintindicators from "../app/space/client/src/paint-indicators";
import * as paintrays from "../app/space/client/src/paint-rays";
import * as paintsetups from "../app/space/client/src/paint-setups";
import * as perf from "../app/space/client/src/perf";
import * as pick from "../app/space/client/src/pick";
import * as prefs from "../app/space/client/src/prefs";
import * as quickswitch from "../app/space/client/src/quickswitch";
import * as raydrag from "../app/space/client/src/raydrag";
import * as rsi from "../app/space/client/src/rsi";
import * as setupform from "../app/space/client/src/setupform.js";
import * as tickersearch from "../app/space/client/src/tickersearch";
import * as undo from "../app/space/client/src/undo";

type Any = any;

const read = (rel: string) => readFileSync(new URL(rel, import.meta.url), "utf8");
export const APP_SRC = read("../app/space/client/src/App.tsx");
export const CONTROLS_SRC = read("../app/space/client/src/controls.tsx");
export const PAINTCURSOR_SRC = read("../app/space/client/src/paint-cursor.ts");
export const PAINTINDICATORS_SRC = read("../app/space/client/src/paint-indicators.ts");
export const PAINTSETUPS_SRC = read("../app/space/client/src/paint-setups.ts");
export const QUICKSWITCHVIEW_SRC = read("../app/space/client/src/quickswitchview.tsx");
export const RAYPLACING_SRC = read("../app/space/client/src/rayplacing.ts");
export const RSIPANE_SRC = read("../app/space/client/src/rsipane.tsx");
export const SETUPFORM_SRC = read("../app/space/client/src/setupform.ts");
export const SETUPFORM_PANE_SRC = read("../app/space/client/src/setupform.tsx");
export const TICKERPANE_SRC = read("../app/space/client/src/tickerpane.tsx");
export const TPTLINK_SRC = read("../app/space/client/src/tptlink.tsx");
export const THEME = JSON.parse(read("../core/theme.json"));
export const FIXTURE = JSON.parse(read("./fixtures/eth-1d4h-20261218.json"));

const noop = () => {};
const MODULES: Record<string, unknown> = {
  ...axislabels, ...cursor, ...debuglog, ...drawaim, ...history,
  ...live, ...manage, ...paintcursor, ...paintindicators, ...paintrays, ...paintsetups, ...perf, ...pick, ...prefs, ...quickswitch,
  ...raydrag, ...rsi, ...setupform, ...tickersearch, ...undo,
  debugLog: noop,
  debugLogThrottled: noop,
  debugEventDetail: () => "",
};

/** Source of one named function in App.tsx, closing brace included. */
export function fnSource(name: string): string {
  const m = new RegExp(`^( *)(?:async )?function ${name}\\(`, "m").exec(APP_SRC);
  if (!m) throw new Error(`App.tsx has no function ${name}`);
  const close = `\n${m[1]}}\n`;
  const end = APP_SRC.indexOf(close, m.index);
  if (end < 0) throw new Error(`App.tsx function ${name} has no end`);
  return APP_SRC.slice(m.index, end + close.length);
}

/** Text from `start` (must be unique) up to the next `end`. */
export function slice(start: string, end: string, src = APP_SRC): string {
  const i = src.indexOf(start);
  if (i < 0) throw new Error(`slice start not found: ${start}`);
  if (src.indexOf(start, i + 1) >= 0) throw new Error(`slice start not unique: ${start}`);
  const j = src.indexOf(end, i + start.length);
  if (j < 0) throw new Error(`slice end not found: ${end}`);
  return src.slice(i, j);
}

const transpiler = new Bun.Transpiler({ loader: "tsx" });

export function load(
  code: string,
  names: string[],
  scope: Record<string, unknown> = {},
): Any {
  const js = transpiler.transformSync(`${code}\n__out({ ${names.join(", ")} });\n`);
  const calls: [string, ...unknown[]][] = [];
  let out: Record<string, unknown> = {};
  const env: Record<string, unknown> = {
    ...MODULES,
    ...HELPERS,
    ...scope,
    __out: (v: Record<string, unknown>) => { out = v; },
  };
  const proxy = new Proxy(env, {
    has: (t, k) => typeof k === "string" && (Object.hasOwn(t, k) || !(k in globalThis)),
    get: (t, k) => {
      if (typeof k !== "string") return undefined;
      if (Object.hasOwn(t, k)) return t[k];
      if (/^set[A-Z]/.test(k)) return (...args: unknown[]) => { calls.push([k, ...args]); };
      throw new Error(`App.tsx code read an unstubbed name: ${k}`);
    },
  });
  new Function("__scope", `with (__scope) {\n${js}\n}`)(proxy);
  return { ...out, calls };
}

export function loadFns(names: string[], scope: Record<string, unknown> = {}): Any {
  return load(names.map(fnSource).join("\n"), names, scope);
}

// Module-level App.tsx helpers (theme, date text). Anchor and
// expiry math moved to setupform.ts, Epic 6.3; fmtExpiryShort to
// paint-setups.ts, Epic 6.7.
const HELPER_NAMES = [
  "TIMEFRAMES", "TF_SLIDE_ROWS", "FALLBACK_THEME", "hex", "rgba", "fmtPrice",
  "barFormatters",
];
let HELPERS: Any = {};
HELPERS = load(
  slice("const TIMEFRAMES: Timeframe[] =", "interface Store {"),
  HELPER_NAMES,
);
delete HELPERS.calls;
export const helpers: Any = { ...setupform, ...HELPERS };

// ---- fake chart: bar i is centered at X0 + i * SP, with the
// library's own semantics (coordinateToLogical is ceil,
// logicalToCoordinate is 0 for a non-integer) ----
export const SP = 10;
export const X0 = 5;
export const WIDTH = 800;
export const HEIGHT = 600;
export const AXIS_W = 80;
export const TIME_H = 28;
export const PANE_W = WIDTH - AXIS_W;
export const PANE_H = HEIGHT - TIME_H;
export const xOf = (idx: number) => X0 + idx * SP;
// Log price scale, 120 at y=400.
export const yOf = (price: number) => 400 - 1000 * Math.log(price / 120);
export const priceAt = (y: number) => 120 * Math.exp((400 - y) / 1000);

export interface Range { from: number; to: number }

export function fakeChart(range: Range = { from: 100, to: 200 }) {
  const sets: Range[] = [];
  const options: Any[] = [];
  const timeScale = {
    getVisibleLogicalRange: () => range,
    setVisibleLogicalRange: (r: Range) => { range = r; sets.push(r); },
    coordinateToLogical: (x: number) => Math.ceil((x - X0) / SP),
    logicalToCoordinate: (l: number) => (Number.isInteger(l) ? xOf(l) : 0),
    height: () => TIME_H,
  };
  return {
    sets,
    options,
    timeScale: () => timeScale,
    priceScale: () => ({ width: () => AXIS_W }),
    applyOptions: (o: Any) => { options.push(o); },
    clearCrosshairPosition: noop,
  };
}

export function fakeSeries() {
  const priceLines: Any[] = [];
  return {
    priceLines,
    priceToCoordinate: yOf,
    coordinateToPrice: priceAt,
    createPriceLine: (o: Any) => {
      const line = { ...o, applyOptions: (n: Any) => Object.assign(line, n) };
      priceLines.push(line);
      return line;
    },
    removePriceLine: (line: Any) => { priceLines.splice(priceLines.indexOf(line), 1); },
  };
}

export const chartEl = () => ({
  current: {
    clientWidth: WIDTH,
    clientHeight: HEIGHT,
    getBoundingClientRect: () => ({ left: 0, top: 0, width: WIDTH, height: HEIGHT }),
  },
});

/** Chart store with nothing drawn, picked, or hovered. */
export function store(data: Any[], over: Record<string, unknown> = {}): Any {
  return {
    chart: fakeChart(), series: fakeSeries(), futureSeries: null, rsiChart: null,
    priceLines: new Map(), data, dataEpochs: data.map(helpers.candleEpoch),
    dataset: {
      data, fvg: [], lines: [], opens: [], color: "rgba(33,150,243,0.9)",
      computedIndicators: ["fvg", "opens"], barKey: "k",
    },
    theme: THEME, precision: 2, toggles: { ...prefs.DEFAULT_TOGGLES },
    drawings: [], setups: [], symbol: "ETHUSDT", tf: "1d",
    tptSetups: [], tptStale: false,
    exitPick: null, pricePick: null, pickHoverId: null, pickG: { k: "idle" },
    selectedId: null, selectedIdx: null, candidateIdx: null,
    drawAim: null, drawG: { k: "idle" }, drag: null, rayDrag: null,
    hoverIdx: null, snapPrice: null, snapLabel: "", cursorX: null, cursorY: null,
    sticky: null, mouseCursor: false, inspecting: false, rsiCursorValue: null,
    midDots: [], fvgIdx: [], trendIdx: [], openIdx: [],
    axisW: AXIS_W, rsiAxisW: AXIS_W, ctrl: false, shift: false,
    touchActive: false, lastClick: 0, lastPlaceKey: "",
    ...over,
  };
}

// ---- recording canvas ----
export interface Op {
  op: "stroke" | "fill" | "fillRect" | "text";
  style: string;
  width?: number;
  dash?: number[];
  path?: number[][];
  rect?: number[];
  text?: string;
  x?: number;
  clip: number[] | null;
}

export function recordingContext() {
  const ops: Op[] = [];
  let path: number[][] = [];
  let dash: number[] = [];
  let clip: number[] | null = null;
  const stack: (number[] | null)[] = [];
  const point = (...p: number[]) => { path.push(p); };
  const ctx: Any = {
    strokeStyle: "", fillStyle: "", lineWidth: 1, font: "", shadowBlur: 0,
    shadowColor: "", globalAlpha: 1, textAlign: "", textBaseline: "",
    setTransform: noop,
    clearRect: noop,
    save: () => { stack.push(clip); },
    restore: () => { clip = stack.pop() ?? null; },
    beginPath: () => { path = []; },
    moveTo: point,
    lineTo: point,
    arc: point,
    rect: point,
    roundRect: (x: number, y: number, w: number, h: number) => point(x, y, w, h),
    clip: () => { clip = path[path.length - 1] ?? null; },
    setLineDash: (d: number[]) => { dash = [...d]; },
    stroke: () => {
      ops.push({ op: "stroke", style: ctx.strokeStyle, width: ctx.lineWidth, dash, path, clip });
    },
    fill: () => { ops.push({ op: "fill", style: ctx.fillStyle, path, clip }); },
    fillRect: (...rect: number[]) => {
      ops.push({ op: "fillRect", style: ctx.fillStyle, rect, clip });
    },
    fillText: (text: string, x: number) => {
      ops.push({ op: "text", style: ctx.fillStyle, text, x, clip });
    },
    measureText: (text: string) => ({ width: text.length * 6 }),
  };
  return { ctx, ops };
}

/** One real paint() of the store, returned as what it drew. */
export function paint(S: Any, dpr = 1) {
  const main = recordingContext();
  const fvg = recordingContext();
  const canvas = (ctx: Any) => ({ current: { width: 0, height: 0, getContext: () => ctx } });
  const overlayRef = canvas(main.ctx);
  const label = { style: {} as Record<string, string> };
  const priceText = { textContent: "" };
  const countdown = { textContent: "" };
  const fns = loadFns(
    ["paint", "epochLabel", "barSpacingPx", "fractionalLogicalAt", "xAtFractionalLogical"],
    {
      S,
      chartElRef: chartEl(),
      overlayRef,
      fvgCanvasRef: canvas(fvg.ctx),
      lastPriceLabelRef: { current: label },
      lastPriceTextRef: { current: priceText },
      countdownTextRef: { current: countdown },
      rsiExpandedRef: { current: false },
      paintRsiReadout: noop,
      window: { devicePixelRatio: dpr },
    },
  );
  fns.paint();
  return {
    ops: main.ops,
    fvgOps: fvg.ops,
    texts: main.ops.filter((o) => o.op === "text").map((o) => o.text as string),
    strokes: main.ops.filter((o) => o.op === "stroke"),
    priceLines: S.series.priceLines as Any[],
    canvas: overlayRef.current,
    label: label.style,
    priceText: priceText.textContent,
    countdown: countdown.textContent,
  };
}
