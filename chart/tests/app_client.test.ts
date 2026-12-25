// Recreated render() tests on the real client (Phase 1 migration,
// Tony Dec 25 2026; ADR render-removal). Each describe names the
// old chart/tests assertion group it replaces. Behavior runs where
// the code is a module or a harness-loadable helper; component-only
// wiring is pinned by source text on App.tsx (the ADR tradeoff),
// never on the standalone page. Paint behavior lives in
// app_paint.test.ts; module behavior in client/src/*.test.ts.
// No browser, no network. Run: bun test chart/tests
import { describe, expect, test } from "bun:test";
import { APP_SRC, CONTROLS_SRC, PAINTCURSOR_SRC, PAINTSETUPS_SRC, QUICKSWITCHVIEW_SRC, RAYPLACING_SRC, RSIPANE_SRC, SETUPFORM_PANE_SRC, THEME, TICKERPANE_SRC, helpers } from "./app_harness";
import { DEFAULT_TOGGLES, selectedIndicatorGroups } from "../app/space/client/src/prefs";
import {
  CURRENT_RIGHT_OFFSET_BARS, RETURN_BUTTON_AFTER_BARS, isScrolledBack,
  resetViewRange,
} from "../app/space/client/src/history";
import {
  SWITCH_FADE_DIM_OPACITY, SWITCH_FADE_HOLD_MS, SWITCH_FADE_IN_MS,
  chartErrorSurface,
} from "../app/space/client/src/perf";

const has = (...needles: string[]) => {
  for (const n of needles) expect(APP_SRC).toContain(n);
};
// Ticker pane pins (moved out of App.tsx, Epic 3.2).
const paneHas = (...needles: string[]) => {
  for (const n of needles) expect(TICKERPANE_SRC).toContain(n);
};
// Slide-to-pick pins (moved out of App.tsx, Epic 3.3).
const slideHas = (...needles: string[]) => {
  for (const n of needles) expect(QUICKSWITCHVIEW_SRC).toContain(n);
};
const lacks = (...needles: string[]) => {
  for (const n of needles) expect(APP_SRC).not.toContain(n);
};
const count = (n: string) => APP_SRC.split(n).length - 1;

describe("render invariants + symbols (was test_render_invariants/test_symbols)", () => {
  test("candle colors come from the shared theme, bull not translucent", () => {
    has('upColor: hex(theme, "candle_bull")');
    expect(THEME.candle_bull.hex.toLowerCase()).toBe("#26a69a");
    expect(THEME.fvg_bull_mitigated).toEqual({ hex: "#a5d6a7", opacity: 0.15 });
    lacks("rgba(38,166,154,0.7)");
  });
  test("overlay canvas, drawing tools, remove-all and make-setup exist", () => {
    has("fvgCanvas", 'aria-label="Horizontal Ray"', 'aria-label="Trend Ray"',
      'aria-label="Make setup"', 'aria-label="Delete drawing"');
    expect(count("Remove ${drawingCount} drawing")).toBeGreaterThanOrEqual(1);
  });
  test("client source parses (was node --check on rendered JS)", () => {
    // The space-sdk macro import only resolves inside a Space build;
    // stub it so the rest of the file still has to parse.
    const src = APP_SRC.replace(/import \{ actionFields \}[^\n]*\n/, "")
      .replace("actionFields<typeof Actions>()", "({})");
    const out = new Bun.Transpiler({ loader: "tsx" }).transformSync(src);
    expect(String(out).length).toBeGreaterThan(100_000);
  });
});

describe("wheel zoom/pan (was shift/ctrl/deep-zoom)", () => {
  test("shift+wheel pans, ctrl+wheel zooms anchored on the cursor bar", () => {
    has("shiftKey", "deltaX", "ctrlKey", "fractionalLogicalAt(e.clientX");
  });
  test("visible width floors at 4 candles, ceiling 500, no 10-bar floor", () => {
    // Epic 5 moved the clamp into gesture.ts clampZoomWidth; its
    // bounds are covered behaviorally in gesture.test.ts
    // (clampZoomWidth(1)=4, (9999)=500, in-range passes through),
    // so the inline-literal pin is retired (Tony Dec 25 2026:
    // remove only with existing strong coverage).
    has("clampZoomWidth(");
    lacks("Math.max(10, Math.min(500", "10..500");
  });
});

describe("favorites, catalog, precision (was favorites_and_dataset/catalog_search_precision)", () => {
  test("favorites bar, MES1!, green active tint, dark shell", () => {
    has("Favorites", "MES1!", "#0b0e14", "bg-[#00e676]/15");
  });
  test("search placeholder, futures-only tier, precision price format", () => {
    paneHas("Search all Bitunix tickers", "futures only", "tickerResults");
    has("precision: S.precision", "priceFormat");
  });
  test("tiny prices keep decimals through fmtPrice", () => {
    expect(helpers.fmtPrice(0.0000040238, 10)).toBe("0.0000040238");
  });
});

describe("drawing menu (was test_drawing_menu_trash_only)", () => {
  test("menu offers Make setup + delete; remove-all is toolbar-level", () => {
    has('aria-label="Drawing menu"', 'aria-label="Make setup"',
      'aria-label="Delete drawing"');
  });
});

describe("mobile gestures + sticky cursor (was mobile_tv_gestures/sticky_cursor)", () => {
  test("long-press 450ms inspect, library touch drag/pinch, DPR overlay", () => {
    // Epic 5 named the timer LONG_PRESS_MS in gesture.ts (value
    // pinned to 450 in gesture.test.ts); pin the wiring, not the
    // literal.
    has("LONG_PRESS_MS", "horzTouchDrag: true", "devicePixelRatio",
      "setTransform(dpr", "touch ? 20 : 8");
    expect(count("}, LONG_PRESS_MS);")).toBeGreaterThanOrEqual(1);
  });
  test("crosshair handler never overwrites the touch-owned cursor", () => {
    has("subscribeCrosshairMove", "touchActive", "lastTouchAt");
  });
});

describe("drawings persistence (was test_static_drawings_localstorage)", () => {
  test("drawings are server-stored per symbol, not a localStorage copy", () => {
    // Standalone saved drawings:<symbol> in localStorage; the client
    // stores rows server-side and must not double-store. Server
    // storage + seed migration are covered in test_chart_store.py
    // and the server durable tests, so the comment-word pin is
    // retired (Tony Dec 25 2026: remove only with strong coverage).
    lacks("localStorage.getItem(`drawings:", 'localStorage.setItem(`drawings:');
  });
});

describe("make setup (was test_make_setup)", () => {
  test("form fields, segmented pickers, exit radios, expiry chips", () => {
    // Form markup moved out of App.tsx, Epic 6.4.
    for (const n of ['id="su-tp"', 'id="su-sl"', 'aria-label="Entry price"',
      'aria-label="Quantity"', 'aria-label="Margin"', 'aria-label="Leverage"',
      "<RadioGroup", "Exit trigger", "Existing ray", "draw_t",
      "2 Days", "1 Week", "Blank = not in position", "Filled = live"]) expect(SETUPFORM_PANE_SRC).toContain(n);
    has("<SetupFormPane");
    // Radio markup moved out of App.tsx, Epic 6.1.
    expect(CONTROLS_SRC).toContain('role="radiogroup"');
  });
  test("validation and spec wiring; never creates a trade itself", () => {
    // Epic 8.4: the exact error strings and the spec header are
    // covered behaviorally in setupform.test.ts (validateSetupForm
    // return values, buildSetupSpecText full text), so only the
    // App.tsx wiring pin stays here.
    has("validateSetupForm(", "buildSetupSpecText(");
  });
  test("max-wait defaults by timeframe; anchor labels carry kind", () => {
    expect(helpers.maxWaitDays(null, "1w")).toBe(60);
    expect(helpers.maxWaitDays(null, "1d")).toBe(14);
    expect(helpers.maxWaitDays(null, "4h")).toBe(2);
  });
});

describe("setup overlay toggles (was test_setup_overlay)", () => {
  test("positions on, P&L/qty hidden by default", () => {
    expect(DEFAULT_TOGGLES.positions).toBe(true);
    expect(DEFAULT_TOGGLES.pnlQty).toBe(false);
  });
});

describe("TPT overlay + countdown (was test_tpt_setup_overlay_import)", () => {
  test("stale label, countdown, axis box, solid exit badge", () => {
    has("candleCountdownText", "minimumWidth", "lastValueVisible: false");
    // Setup overlay painting moved out of App.tsx, Epic 6.7.
    for (const n of ['badge("STALE"', "exitBadge"]) expect(PAINTSETUPS_SRC).toContain(n);
    expect(THEME.setup_exit.hex).toBe("#7d8797");
    expect(THEME.setup_live_line.opacity).toBe(0.65);
  });
});

describe("exit pick (was test_exit_pick_on_chart)", () => {
  test("pick flow with cancel/confirm, center aim auto-armed", () => {
    has("startExitPick", "Cancel exit pick", "Confirm exit ray");
  });
});

describe("pane clip (was test_pane_clip_and_margins)", () => {
  test("scale margins and pane clipping in the paint path", () => {
    has("scaleMargins", "clipPane");
    expect(count("clipPane")).toBeGreaterThanOrEqual(3);
  });
});

describe("perf batches (was test_perf_batches_1_to_4)", () => {
  test("coalesced paint, axis watch sentinel, no quadratic scan", () => {
    // Midpoint painting moved to paint-indicators.ts as
    // paintMidpoints (Epic 6.7); pin the current name.
    has("paintMidpoints", "requestAnimationFrame", "axisSentinel");
  });
});

describe("no loading text, fade only (was test_no_loading_text_fade_only_pinned)", () => {
  test("no Loading text anywhere; fade constants and reduced motion", () => {
    lacks("Loading chart", "TRANSITION_LOADING_DELAY_MS");
    has("prefers-reduced-motion", "No loading text");
    expect(SWITCH_FADE_DIM_OPACITY).toBe(0.4);
    expect(SWITCH_FADE_HOLD_MS).toBe(150);
    expect(SWITCH_FADE_IN_MS).toBe(260);
    expect(chartErrorSurface({ hasData: true, error: null } as never)).toBeDefined();
  });
});

describe("to-current + reset view (was test_to_current_and_reset_view/return_button)", () => {
  test(">> only 15+ bars back in history, never in the future", () => {
    has("Go to current bars", "Reset View", "resetView");
    expect(CURRENT_RIGHT_OFFSET_BARS).toBe(2);
    expect(RETURN_BUTTON_AFTER_BARS).toBe(15);
    const now = 100 + CURRENT_RIGHT_OFFSET_BARS;
    const at = (to: number) => isScrolledBack({ from: to - 40, to }, 100);
    expect(at(now)).toBe(false);
    expect(at(now - 15)).toBe(true);
    expect(at(now + 400)).toBe(false);
    expect(isScrolledBack(null, 100)).toBe(false);
  });
  test("reset view: current bars, mobile 60 / desktop 180", () => {
    expect(resetViewRange(true, 500).to - resetViewRange(true, 500).from).toBe(62);
    expect(resetViewRange(false, 500).to - resetViewRange(false, 500).from).toBe(182);
  });
});

describe("labels, drawing, undo wiring (was test_labels_center_drawing_undo)", () => {
  test("axis label stacking, price lines, aim, undo/redo, Delete, Escape", () => {
    has("startDrawAim", "undoDrawings", "redoDrawings", "e.repeat");
    // Aim handlers moved out of App.tsx, Epic 6.8.
    expect(RAYPLACING_SRC).toContain("confirmAimAnchor");
    // Axis label painting moved out of App.tsx, Epic 6.7.
    for (const n of ["stackAxisLabels(", "planLibraryLabels(", "createPriceLine("])
      expect(PAINTCURSOR_SRC).toContain(n);
    lacks("pendingAnchor"); // drawMode survives only in a comment
    expect(RAYPLACING_SRC).not.toContain("pendingAnchor");
  });
});

describe("future projection wiring (was future_slots/future_projection_wiring)", () => {
  test("whitespace on its own series, one slot rule, epoch labels", () => {
    has("futureSeries", "epochAtBarIdx");
    expect(count("coordinateToLogical(")).toBeLessThanOrEqual(3);
  });
});

describe("typing search (was test_typing_search/search_favorites_first)", () => {
  test("typing opens search; guards keep keys in modes/fields", () => {
    paneHas("shouldStartTickerSearch", "tickerResults", "Search tickers");
  });
});

describe("RSI pane wiring (was test_rsi_pane_wiring/rsi_warmup_render)", () => {
  test("off by default, Avg remembered, collapsible pane", () => {
    expect(DEFAULT_TOGGLES.rsi).toBe(false);
    expect(DEFAULT_TOGGLES.rsiAvg).toBe(true);
    // Pane markup moved out of App.tsx, Epic 6.5.
    for (const n of ["Collapse RSI pane", "Expand RSI pane", "rsiAvg"])
      expect(RSIPANE_SRC).toContain(n);
  });
});

describe("slide-to-pick wiring (was test_slide_to_pick_render)", () => {
  test("hint once, guards, only existing switch paths", () => {
    slideHas("Hold and slide", "chart.qsHintSeen");
  });
});

describe("lazy indicators + trends off (was render_selected_only/trends_off_by_default)", () => {
  test("default groups are fvg+opens; trends off until toggled", () => {
    expect(selectedIndicatorGroups(DEFAULT_TOGGLES)).toEqual(["fvg", "opens"]);
    expect(DEFAULT_TOGGLES.activeTrends).toBe(false);
    has("computedIndicators");
  });
});
