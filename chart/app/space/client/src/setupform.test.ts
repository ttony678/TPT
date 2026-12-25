import { describe, expect, test } from "bun:test";
import {
  anchorLabel,
  buildSetupSpecText,
  buildTrendAnchorCopyText,
  expiryMs,
  fmtAnchor,
  fmtMaxWait,
  maxWaitDays,
  maxWaitMs,
  validateSetupForm,
  type SetupDrawing,
  type SetupFormContext,
  type SetupFormFields,
  type SetupFormResult,
  type SetupSpecInput,
} from "./setupform.js";

const NOW = new Date(2026, 11, 20, 12, 0).getTime();
const CREATED = Date.UTC(2026, 11, 20, 20, 0) / 1000;

// Smallest valid form: spot, watching, no TP/SL/exit.
const fields = (over: Partial<SetupFormFields> = {}): SetupFormFields => ({
  direction: "long",
  trigger: "close",
  tf: "1d",
  tp: "",
  sl: "",
  size: "2",
  instrument: "spot",
  margin: "",
  leverage: "",
  category: "thesis",
  entry: "",
  entryTime: "",
  exit: "none",
  exitLine: "",
  exitPrice: "",
  maxWait: "",
  ...over,
});
const context = (over: Partial<SetupFormContext> = {}): SetupFormContext => ({
  drawingId: 5,
  lineTf: "4h",
  setups: [],
  createdBaseMs: CREATED * 1000,
  nowMs: NOW,
  ...over,
});
const errorOf = (f: Partial<SetupFormFields>, c: Partial<SetupFormContext> = {}) => {
  const r = validateSetupForm(fields(f), context(c));
  return r.ok ? null : r.error;
};
const setupOf = (
  f: Partial<SetupFormFields> = {},
  c: Partial<SetupFormContext> = {},
): SetupFormResult => {
  const r = validateSetupForm(fields(f), context(c));
  if (!r.ok) throw new Error(r.error);
  return r.setup;
};
const futures = { instrument: "futures", size: "", margin: "100", leverage: "5" };
const filled = { entry: "120.5", entryTime: "2026-12-20T11:30" };

// Every message, in check order: [message, fields, context].
const ERRORS: [string, Partial<SetupFormFields>, Partial<SetupFormContext>?][] = [
  ["Pick a direction.", { direction: "" }],
  ["Pick Close, Limit, or Market.", { trigger: "" }],
  ["Market means already in position: fill the entry price and time.", { trigger: "market", entry: "  " }],
  ["Pick a category (thesis or reps).", { category: "" }],
  ["Pick Spot or Futures.", { instrument: "" }],
  ["Quantity must be a number above 0.", { size: "" }],
  ["Margin must be a number above 0.", { ...futures, margin: "0" }],
  ["Leverage must be a number above 0.", { ...futures, leverage: "x" }],
  ["TP must be a number above 0, or blank for no TP.", { tp: "-1" }],
  ["SL must be a number above 0, or blank for no SL.", { sl: "abc" }],
  ["Entry price must be a number above 0, or blank for watching.", { ...filled, entry: "0" }],
  ["Pick the entry time so the fill anchors on the chart.", { ...filled, entryTime: "" }],
  ["Entry time is in the future.", { ...filled, entryTime: "2026-12-20T13:01" }],
  ["Pick an existing exit ray on the chart.", { exit: "existing" }],
  ["Draw the exit ray on the chart, or pick another exit.", { exit: "draw_t" }],
  ["Exit ray is still saving; try again in a moment.", { exit: "existing", exitLine: "-3" }],
  ["Exit price must be a number above 0.", { exit: "price", exitPrice: "0" }],
  ["Drawing is still saving; try again in a moment.", {}, { drawingId: -1 }],
];

describe("validateSetupForm errors", () => {
  for (const [message, f, c] of ERRORS)
    test(message, () => expect(errorOf(f, c)).toBe(message));

  test("first failing check wins, in this exact order", () => {
    // Everything wrong at once; fix one field at a time.
    const f = fields({
      direction: "", trigger: "", category: "", instrument: "", size: "",
      margin: "", leverage: "", tp: "x", sl: "x", entry: "",
      entryTime: "", exit: "existing", exitLine: "", exitPrice: "",
    });
    const c = context({ drawingId: -1 });
    const fixes: Partial<SetupFormFields>[] = [
      { direction: "short" },
      { trigger: "market" },
      { entry: "x" },
      { category: "reps" },
      { instrument: "spot" },
      { size: "1", instrument: "futures" },
      { margin: "10" },
      { leverage: "2" },
      { tp: "1" },
      { sl: "1" },
      { entry: "1" },
      { entryTime: "2026-12-21T00:00" },
      { entryTime: "2026-12-20T11:00" },
      { exit: "draw_h" },
      { exitLine: "-2" },
      { exitLine: "", exit: "price" },
      { exitPrice: "9" },
    ];
    const seen: string[] = [];
    const push = () => {
      const r = validateSetupForm(f, c);
      seen.push(r.ok ? "ok" : r.error);
    };
    push();
    for (const fix of fixes) {
      Object.assign(f, fix);
      push();
    }
    c.drawingId = 5;
    push();
    expect(seen).toEqual([...ERRORS.map(([m]) => m), "ok"]);
  });

  test("draw_h needs its ray too; a pending ray blocks any exit kind", () => {
    expect(errorOf({ exit: "draw_h" })).toBe("Draw the exit ray on the chart, or pick another exit.");
    expect(errorOf({ exit: "none", exitLine: "-3" })).toBe("Exit ray is still saving; try again in a moment.");
  });
  test("entry time may run up to one hour ahead", () => {
    expect(errorOf({ ...filled, entryTime: "2026-12-20T13:00" })).toBeNull();
  });
});

describe("validateSetupForm parsing", () => {
  test("minimal form: blanks become null, watching", () => {
    expect(setupOf()).toEqual({
      drawingId: 5, direction: "long", trigger: "close", tf: "1d", lineTf: "4h",
      tp: null, sl: null, instrument: "spot", size: 2, margin: null, leverage: null,
      category: "thesis", status: "watching", entryPrice: null, entryTime: null,
      exitDrawingId: null, exitPrice: null, maxWait: null, createdAt: CREATED,
    });
  });
  test("fully filled futures form, numbers trimmed", () => {
    expect(setupOf({
      direction: "short", trigger: "market", tf: "1h", tp: " 100.5 ", sl: " 130 ",
      instrument: "futures", size: "9", margin: " 250 ", leverage: " 3 ",
      category: "reps", entry: " 120.5 ", entryTime: "2026-12-20T11:30",
      exit: "existing", exitLine: "6", exitPrice: "77", maxWait: "2 weeks",
    })).toEqual({
      drawingId: 5, direction: "short", trigger: "market", tf: "1h", lineTf: "4h",
      tp: 100.5, sl: 130, instrument: "futures", size: null, margin: 250, leverage: 3,
      category: "reps", status: "live", entryPrice: 120.5,
      entryTime: new Date(2026, 11, 20, 11, 30).getTime() / 1000,
      exitDrawingId: 6, exitPrice: null, maxWait: "2 weeks", createdAt: CREATED,
    });
  });
  test("direction, trigger, tf, category pass through", () => {
    for (const direction of ["long", "short"] as const)
      expect(setupOf({ direction }).direction).toBe(direction);
    for (const trigger of ["close", "line_limit"] as const)
      expect(setupOf({ trigger }).trigger).toBe(trigger);
    for (const tf of ["30m", "1h", "4h", "1d", "1w"] as const)
      expect(setupOf({ tf }).tf).toBe(tf);
    for (const category of ["thesis", "reps"] as const)
      expect(setupOf({ category }).category).toBe(category);
  });
  test("spot ignores margin/leverage; futures ignores quantity", () => {
    expect(setupOf({ margin: "x", leverage: "x" })).toMatchObject({ size: 2, margin: null, leverage: null });
    expect(setupOf({ ...futures, size: "x" })).toMatchObject({ size: null, margin: 100, leverage: 5 });
  });
  test("entry time without an entry price is ignored", () => {
    expect(setupOf({ entryTime: "2030-01-01T00:00" })).toMatchObject({ status: "watching", entryTime: null });
  });
  test("exit kinds keep only their own value", () => {
    for (const exit of ["existing", "draw_t", "draw_h"])
      expect(setupOf({ exit, exitLine: "6", exitPrice: "110" })).toMatchObject({ exitDrawingId: 6, exitPrice: null });
    expect(setupOf({ exit: "price", exitLine: "6", exitPrice: " 110 " })).toMatchObject({ exitDrawingId: null, exitPrice: 110 });
    expect(setupOf({ exit: "none", exitLine: "6", exitPrice: "110" })).toMatchObject({ exitDrawingId: null, exitPrice: null });
  });
  test("saved setup on the line keeps created time and exact fill seconds", () => {
    const minute = new Date(2026, 11, 20, 11, 30).getTime() / 1000;
    const setups = [
      { drawingId: 4, createdAt: 1, entryTime: 1 },
      { drawingId: 5, createdAt: 777, entryTime: minute + 42 },
    ];
    expect(setupOf(filled, { setups })).toMatchObject({ createdAt: 777, entryTime: minute + 42 });
    // Edited to another minute: the field wins.
    expect(setupOf({ ...filled, entryTime: "2026-12-20T11:31" }, { setups }).entryTime).toBe(minute + 60);
  });
});

const T0 = Date.UTC(2026, 11, 1) / 1000;
const DAY = 86400;
type Data = SetupSpecInput["data"];
const data = [
  { time: "2026-12-01", open: 100, high: 110, low: 90, close: 105 },
  { time: "2026-12-02", open: 105, high: 120, low: 95, close: 115 },
  { time: "2026-12-03", open: 115, high: 118, low: 80, close: 90 },
] as Data;
const level: SetupDrawing = { id: 5, type: "h", a: { price: 110, time: T0 } };
const up: SetupDrawing = { id: 5, type: "t", a: { price: 90, time: T0 }, b: { price: 95, time: T0 + DAY } };
const down: SetupDrawing = { id: 6, type: "t", a: { price: 120, time: T0 + DAY }, b: { price: 118, time: T0 + 2 * DAY } };
const FOOTER = "footer line";
const spec = (over: Partial<SetupSpecInput> = {}) =>
  buildSetupSpecText({
    setup: setupOf(), symbol: "ETHUSDT", drawing: level, drawings: [level, down],
    data, lineTf: "1d", exit: "none", footer: FOOTER, ...over,
  });

describe("buildSetupSpecText", () => {
  test("spot, watching, no TP/SL/exit", () => {
    expect(spec()).toBe([
      "Make setup (confirm before creating):",
      "ETHUSDT long, spot, thesis, watching",
      "Trigger: Close trigger, 1d close over level (H level)",
      "Max wait: default for 1d (2 weeks) from created, expires Jan 3, 12:00 PM PT",
      "Line: horizontal ray, log scale, line timeframe 1d",
      "Anchors: 2026-12-01 @ 110",
      "Chart feed: BITUNIX:ETHUSDT (Bitunix spot)",
      "TP: none",
      "Exit: none",
      "Quantity: 2",
      "Stop: none",
      "footer line",
    ].join("\n"));
  });
  test("futures, live, TP/SL, exit ray, max wait, non-USDT feed", () => {
    const setup: SetupFormResult = {
      ...setupOf({
        ...futures, direction: "short", trigger: "market", tf: "4h", category: "reps",
        tp: "80.5", sl: "125", ...filled, exit: "existing", exitLine: "6", maxWait: "3 days",
      }),
      entryTime: Date.UTC(2026, 11, 20, 19, 30, 42) / 1000,
    };
    expect(spec({ setup, symbol: "MES1!", drawing: up, lineTf: "4h", exit: "existing" })).toBe([
      "Make setup (confirm before creating):",
      "MES1! short, futures, reps, live",
      "Trigger: Market, already in position (L+)",
      "Max wait: 3 days from created, expires Dec 23, 12:00 PM PT",
      "Line: trend ray, log scale, line timeframe 4h",
      "Anchors: 2026-12-01 00:00 UTC @ 90 -> 2026-12-02 00:00 UTC @ 95",
      "Chart feed: confirm chart feed",
      "Entry: 120.5 at Dec 20, 11:30 AM PT (2026-12-20T19:30:42.000Z)",
      "TP: 80.5",
      "Exit: close over exit line (H-) 2026-12-02 00:00 UTC @ 120 -> 2026-12-03 00:00 UTC @ 118",
      "Margin: 100 USDT, leverage 5x (notional 500 USDT)",
      "Stop: 125",
      "footer line",
    ].join("\n"));
  });
  test("limit trigger names the slope", () => {
    const setup = setupOf({ trigger: "line_limit" });
    const flat: SetupDrawing = { ...up, b: { price: 90, time: T0 + DAY } };
    expect(spec({ setup, drawing: up })).toContain("Trigger: Limit, resting inside the uptrend (0.3% buffer) (L+)\n");
    expect(spec({ setup, drawing: down })).toContain("Trigger: Limit, resting inside the downtrend (0.3% buffer) (H-)\n");
    expect(spec({ setup, drawing: flat })).toContain("Trigger: Limit, resting inside the level (0.3% buffer) (");
  });
  test("short close trigger and level exit ray", () => {
    const setup = setupOf({ direction: "short", exit: "existing", exitLine: "5" });
    const text = spec({ setup, drawing: down, exit: "existing" });
    expect(text).toContain("Trigger: Close trigger, 1d close under downtrend (H-)\n");
    expect(text).toContain("Exit: close over exit line (H level) 2026-12-01 @ 110\n");
  });
  test("exit price, and an exit ray that is gone", () => {
    const priced = setupOf({ exit: "price", exitPrice: "101.5" });
    expect(spec({ setup: priced, exit: "price" })).toContain("Exit: close under 101.5\n");
    const gone = setupOf({ exit: "draw_t", exitLine: "99" });
    expect(spec({ setup: gone, exit: "draw_t" })).toContain("Exit: draw new exit line on chart\n");
    expect(spec({ setup: gone, exit: "existing" })).toContain("Exit: none\n");
  });
});

describe("anchor and expiry text", () => {
  test("anchor labels: kinds, mixed kinds, unknown price, future", () => {
    const h = (price: number, time = T0): SetupDrawing => ({ id: 1, type: "h", a: { price, time } });
    expect([110, 90, 100, 105].map((p) => anchorLabel(data, h(p)))).toEqual(["H level", "L level", "O level", "C level"]);
    expect(anchorLabel(data, h(110, T0 + DAY))).toBe("M level");
    expect(anchorLabel(data, h(111))).toBe("? level");
    expect(anchorLabel(data, h(90, T0 + 9 * DAY))).toBe("? level");
    expect(anchorLabel(data, { ...up, b: { price: 120, time: T0 + DAY } })).toBe("L/H+");
  });
  test("anchor text: date only on 1d/1w, price to 8 digits", () => {
    const an = { price: 0.123456789, time: T0 + 5400 };
    expect(fmtAnchor(an, "1w")).toBe("2026-12-01 @ 0.12345679");
    expect(fmtAnchor(an, "1h")).toBe("2026-12-01 01:30 UTC @ 0.12345679");
  });
  test("trend anchor copy text: symbol, tf, kinds, epochs; horizontal null", () => {
    expect(
      buildTrendAnchorCopyText({
        symbol: "ETHUSDT",
        tf: "1d",
        drawing: up,
        data,
      }),
    ).toBe(
      [
        "ETHUSDT 1d trend anchors (log scale)",
        `A: 2026-12-01 @ 90 (L) [epoch ${T0}]`,
        `B: 2026-12-02 @ 95 (L) [epoch ${T0 + DAY}]`,
      ].join("\n"),
    );
    expect(
      buildTrendAnchorCopyText({
        symbol: "ETHUSDT",
        tf: "1d",
        drawing: level,
        data,
      }),
    ).toBeNull();
  });
  test("max wait defaults, units, composites, expiry", () => {
    expect(["1w", "1d", "4h", "1h", "30m"].map((tf) => maxWaitDays(null, tf as SetupFormFields["tf"]))).toEqual([60, 14, 2, 2, 2]);
    expect([1, 2, 7, 14, 30, 60].map(fmtMaxWait)).toEqual(["1 day", "2 days", "1 week", "2 weeks", "1 month", "2 months"]);
    expect(maxWaitMs("4 days 17 hours 5 minutes", "1d")).toBe(((4 * 24 + 17) * 60 + 5) * 60000);
    expect(expiryMs(1000, null, "4h")).toBe(1000 * 1000 + 2 * DAY * 1000);
  });
});
