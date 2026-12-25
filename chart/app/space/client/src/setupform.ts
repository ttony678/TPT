// Make setup form data and checks, moved out of App.tsx unchanged
// (Epic 6.3): field parsing + validation, the copied setup spec
// text, and the anchor/expiry text helpers the spec needs. Pure:
// form state, clipboard, and saving stay in App.tsx.
import type { api, ApiResponse } from "./api";

type ChartPayload = ApiResponse<typeof api, "getChart">;
type Candle = ChartPayload["dataset"]["data"][number];
type Timeframe = ChartPayload["tf"];
type Setup = ApiResponse<typeof api, "listSetups">["setups"][number];

// The parts of App's drawings the form reads.
export interface SetupAnchor {
  price: number;
  time: number;
}
export interface SetupDrawing {
  id: number;
  type: "h" | "t";
  a: SetupAnchor;
  b?: SetupAnchor;
}

// Raw form values as typed or picked; "" = blank / not picked.
export interface SetupFormFields {
  direction: string;
  trigger: string;
  tf: Timeframe;
  tp: string;
  sl: string;
  size: string;
  instrument: string;
  margin: string;
  leverage: string;
  category: string;
  entry: string;
  entryTime: string; // datetime-local value
  exit: string; // none | existing | draw_t | draw_h | price
  exitLine: string; // drawing id
  exitPrice: string;
  maxWait: string;
}

export interface SetupFormContext {
  drawingId: number; // negative = still saving
  lineTf: Timeframe;
  // Saved setups: the one on this drawing keeps its created
  // time and exact fill seconds.
  setups: Pick<Setup, "drawingId" | "createdAt" | "entryTime">[];
  createdBaseMs: number;
  nowMs: number;
}

export type SetupFormResult = Omit<Setup, "id" | "symbol">;

export interface SetupSpecInput {
  setup: SetupFormResult;
  symbol: string;
  drawing: SetupDrawing;
  drawings: SetupDrawing[]; // exit ray lookup
  data: Candle[]; // anchor O/H/L/C/M labels
  lineTf: Timeframe;
  exit: string; // the form's exit kind
  footer: string;
}

export function candleEpoch(c: Candle): number {
  return typeof c.time === "number" ? c.time : Date.parse(c.time) / 1000;
}

// Make setup helpers, ported from core render() (anchorKind /
// anchorLabel / fmtAnchor / buildSetupSpec).
export function anchorKind(data: Candle[], an: SetupAnchor): string {
  // Future anchor (Dec 23 2026 projection): no candle owns
  // its levels, never borrow the live bar's.
  const last = data[data.length - 1];
  if (last && an.time > candleEpoch(last)) return "?";
  let best: Candle | null = null;
  let bd = 1e18;
  for (const r of data) {
    const dd = Math.abs(candleEpoch(r) - an.time);
    if (dd < bd) {
      bd = dd;
      best = r;
    }
  }
  if (!best) return "?";
  const levels: [string, number][] = [
    ["H", best.high],
    ["L", best.low],
    ["O", best.open],
    ["C", best.close],
    ["M", (best.open + best.close) / 2],
  ];
  for (const [lab, pr] of levels) if (Math.abs(pr - an.price) < 1e-9) return lab;
  return "?";
}
export function anchorLabel(data: Candle[], d: SetupDrawing): string {
  if (d.type === "h" || !d.b) return `${anchorKind(data, d.a)} level`;
  const ka = anchorKind(data, d.a);
  const kb = anchorKind(data, d.b);
  const sign = d.b.price > d.a.price ? "+" : d.b.price < d.a.price ? "-" : "";
  return `${ka === kb ? ka : `${ka}/${kb}`}${sign}`;
}
export function fmtAnchor(an: SetupAnchor, lineTf: Timeframe): string {
  const d = new Date(an.time * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  const date = `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
  const time = `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
  return `${lineTf === "1d" || lineTf === "1w" ? date : `${date} ${time} UTC`} @ ${Number(an.price.toPrecision(8))}`;
}

// Trend anchor copy (Tony Dec 25 2026): paste into Trade
// Assistant instead of screenshotting the line. The drawing
// itself stores only anchor time+price, so symbol and chart
// timeframe come from the current view; epoch seconds ride
// along for exact parsing, anchor kind when it snaps to a
// loaded candle level.
export function buildTrendAnchorCopyText(args: {
  symbol: string;
  tf: Timeframe;
  drawing: SetupDrawing;
  data: Candle[];
}): string | null {
  const { symbol, tf, drawing: d, data } = args;
  if (d.type !== "t" || !d.b) return null;
  const line = (label: string, an: SetupAnchor) => {
    const kind = anchorKind(data, an);
    return `${label}: ${fmtAnchor(an, tf)}${kind === "?" ? "" : ` (${kind})`} [epoch ${Math.round(an.time)}]`;
  };
  return [
    `${symbol} ${tf} trend anchors (log scale)`,
    line("A", d.a),
    line("B", d.b),
  ].join("\n");
}

// Expiry helpers, ported from core render() (maxWaitDays /
// fmtMaxWait / expiryMs / fmtExpiry). Space createdAt is epoch
// seconds from the setups table; core localStorage uses ms.
export function maxWaitDays(mw: string | null, tf: Timeframe): number {
  if (mw) {
    const m = /^(\d+)\s*(day|week|month)/.exec(mw);
    if (m) return Number(m[1]) * (m[2] === "day" ? 1 : m[2] === "week" ? 7 : 30);
  }
  return tf === "1w" ? 60 : tf === "1d" ? 14 : 2;
}
export function fmtMaxWait(days: number): string {
  if (days % 30 === 0) return `${days / 30}${days === 30 ? " month" : " months"}`;
  if (days % 7 === 0) return `${days / 7}${days === 7 ? " week" : " weeks"}`;
  return `${days}${days === 1 ? " day" : " days"}`;
}
// Hour/minute precision (core fmtMaxWaitMs): a calendar pick
// keeps its exact time, so max_wait can be composite
// ("4 days 17 hours 5 minutes"); chips stay whole units.
export function maxWaitMs(mw: string | null, tf: Timeframe): number {
  if (mw) {
    let ms = 0;
    let hit = false;
    for (const m of mw.matchAll(/(\d+)\s*(month|week|day|hour|minute)/g)) {
      hit = true;
      ms +=
        Number(m[1]) *
        ({ month: 2592000000, week: 604800000, day: 86400000, hour: 3600000, minute: 60000 }[
          m[2] as string
        ] ?? 0);
    }
    if (hit) return ms;
  }
  return maxWaitDays(mw, tf) * 86400000;
}
export function expiryMs(createdAtSec: number, mw: string | null, tf: Timeframe): number {
  return createdAtSec * 1000 + maxWaitMs(mw, tf);
}
export function fmtExpiry(ms: number): string {
  return (
    new Date(ms).toLocaleString("en-US", {
      timeZone: "America/Los_Angeles",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    }) + " PT"
  );
}

// First failing check wins.
export function validateSetupForm(
  fields: SetupFormFields,
  context: SetupFormContext,
): { ok: true; setup: SetupFormResult } | { ok: false; error: string } {
  const tp = fields.tp.trim();
  const sl = fields.sl.trim();
  const size = fields.size.trim();
  const margin = fields.margin.trim();
  const leverage = fields.leverage.trim();
  const entry = fields.entry.trim();
  const exitPrice = fields.exitPrice.trim();
  if (!fields.direction) return { ok: false, error: "Pick a direction." };
  if (!fields.trigger) return { ok: false, error: "Pick Close, Limit, or Market." };
  if (fields.trigger === "market" && entry === "") return { ok: false, error: "Market means already in position: fill the entry price and time." };
  if (!fields.category) return { ok: false, error: "Pick a category (thesis or reps)." };
  if (!fields.instrument) return { ok: false, error: "Pick Spot or Futures." };
  if (fields.instrument === "spot" && !(Number(size) > 0)) return { ok: false, error: "Quantity must be a number above 0." };
  if (fields.instrument === "futures" && !(Number(margin) > 0)) return { ok: false, error: "Margin must be a number above 0." };
  if (fields.instrument === "futures" && !(Number(leverage) > 0)) return { ok: false, error: "Leverage must be a number above 0." };
  if (tp !== "" && !(Number(tp) > 0)) return { ok: false, error: "TP must be a number above 0, or blank for no TP." };
  if (sl !== "" && !(Number(sl) > 0)) return { ok: false, error: "SL must be a number above 0, or blank for no SL." };
  if (entry !== "" && !(Number(entry) > 0)) return { ok: false, error: "Entry price must be a number above 0, or blank for watching." };
  const entryMs = entry !== "" ? new Date(fields.entryTime).getTime() : NaN;
  if (entry !== "" && !Number.isFinite(entryMs)) return { ok: false, error: "Pick the entry time so the fill anchors on the chart." };
  if (entry !== "" && entryMs > context.nowMs + 3600_000) return { ok: false, error: "Entry time is in the future." };
  if (fields.exit === "existing" && !fields.exitLine) return { ok: false, error: "Pick an existing exit ray on the chart." };
  if ((fields.exit === "draw_t" || fields.exit === "draw_h") && !fields.exitLine) return { ok: false, error: "Draw the exit ray on the chart, or pick another exit." };
  if (fields.exitLine && Number(fields.exitLine) < 0) return { ok: false, error: "Exit ray is still saving; try again in a moment." };
  if (fields.exit === "price" && !(Number(exitPrice) > 0)) return { ok: false, error: "Exit price must be a number above 0." };
  if (context.drawingId < 0) return { ok: false, error: "Drawing is still saving; try again in a moment." };
  const existing = context.setups.find((x) => x.drawingId === context.drawingId);
  const setup: SetupFormResult = {
    drawingId: context.drawingId,
    direction: fields.direction as Setup["direction"],
    trigger: fields.trigger as Setup["trigger"],
    tf: fields.tf,
    lineTf: context.lineTf,
    tp: tp === "" ? null : Number(tp),
    sl: sl === "" ? null : Number(sl),
    instrument: fields.instrument as Setup["instrument"],
    size: fields.instrument === "spot" ? Number(size) : null,
    margin: fields.instrument === "futures" ? Number(margin) : null,
    leverage: fields.instrument === "futures" ? Number(leverage) : null,
    category: fields.category as Setup["category"],
    // No status picker: derived from entry presence (core).
    status: entry !== "" ? "live" : "watching",
    entryPrice: entry !== "" ? Number(entry) : null,
    // Exact fill time from the pane field (live trade v1);
    // the field is minute-precision, so an unedited reopen
    // keeps the saved seconds instead of truncating them.
    // The old candle-start anchor is gone.
    entryTime:
      entry === ""
        ? null
        : existing?.entryTime &&
            Math.floor(existing.entryTime / 60) * 60000 === entryMs
          ? existing.entryTime
          : Math.round(entryMs / 1000),
    exitDrawingId:
      fields.exit === "existing" || fields.exit === "draw_t" || fields.exit === "draw_h"
        ? Number(fields.exitLine)
        : null,
    exitPrice: fields.exit === "price" ? Number(exitPrice) : null,
    maxWait: fields.maxWait || null,
    createdAt: existing ? existing.createdAt : context.createdBaseMs / 1000,
  };
  return { ok: true, setup };
}

export function buildSetupSpecText({
  setup: su,
  symbol,
  drawing: d,
  drawings,
  data,
  lineTf,
  exit,
  footer,
}: SetupSpecInput): string {
  const slope =
    d.type === "h" || !d.b
      ? "level"
      : d.b.price > d.a.price
        ? "uptrend"
        : d.b.price < d.a.price
          ? "downtrend"
          : "level";
  const trigger =
    su.trigger === "line_limit"
      ? `Limit, resting inside the ${slope} (0.3% buffer)`
      : su.trigger === "market"
        ? "Market, already in position"
        : `Close trigger, ${su.tf} close ${su.direction === "long" ? "over" : "under"} ${slope}`;
  const feed = symbol.endsWith("USDT")
    ? `BITUNIX:${symbol} (Bitunix spot)`
    : "confirm chart feed";
  const exitD = su.exitDrawingId
    ? drawings.find((x) => x.id === su.exitDrawingId)
    : undefined;
  const exitText = exitD
    ? `close ${su.direction === "long" ? "under" : "over"} exit line (${anchorLabel(data, exitD)}) ${exitD.type === "h" || !exitD.b ? fmtAnchor(exitD.a, lineTf) : `${fmtAnchor(exitD.a, lineTf)} -> ${fmtAnchor(exitD.b, lineTf)}`}`
    : su.exitPrice
      ? `close ${su.direction === "long" ? "under" : "over"} ${su.exitPrice}`
      : exit === "draw_t" || exit === "draw_h"
        ? "draw new exit line on chart"
        : "none";
  return [
    "Make setup (confirm before creating):",
    `${symbol} ${su.direction}, ${su.instrument}, ${su.category}, ${su.status}`,
    `Trigger: ${trigger} (${anchorLabel(data, d)})`,
    `Max wait: ${su.maxWait ?? `default for ${su.tf} (${fmtMaxWait(maxWaitDays(null, su.tf))})`} from created, expires ${fmtExpiry(expiryMs(su.createdAt, su.maxWait, su.tf))}`,
    `Line: ${d.type === "h" ? "horizontal ray" : "trend ray"}, log scale, line timeframe ${lineTf}`,
    `Anchors: ${d.type === "h" || !d.b ? fmtAnchor(d.a, lineTf) : `${fmtAnchor(d.a, lineTf)} -> ${fmtAnchor(d.b, lineTf)}`}`,
    `Chart feed: ${feed}`,
    ...(su.entryPrice && su.entryTime
      ? [
          `Entry: ${su.entryPrice} at ${fmtExpiry(su.entryTime * 1000)} (${new Date(su.entryTime * 1000).toISOString()})`,
        ]
      : []),
    `TP: ${su.tp === null ? "none" : su.tp}`,
    `Exit: ${exitText}`,
    su.instrument === "futures"
      ? `Margin: ${su.margin} USDT, leverage ${su.leverage}x (notional ${(su.margin ?? 0) * (su.leverage ?? 0)} USDT)`
      : `Quantity: ${su.size}`,
    `Stop: ${su.sl === null ? "none" : su.sl}`,
    // TPT_HOME cutover (Dec 20 2026, TPT ADR-0025): name the
    // create CLI invocation + landing path in the copied spec.
    footer,
  ].join("\n");
}
