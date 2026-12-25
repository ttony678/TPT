import { describe, expect, test } from "bun:test";
import {
  applyTouchedToggles,
  DEFAULT_TOGGLES,
  mergeToggles,
  selectedIndicatorGroups,
  TOGGLE_DEFS,
  indicatorToggleDefs,
  setupToggleDefs,
} from "./prefs";
import { TOGGLE_KEYS } from "../../server/src/shapes";

describe("mergeToggles", () => {
  test("no saved prefs = core defaults", () => {
    expect(mergeToggles(null)).toEqual(DEFAULT_TOGGLES);
    expect(mergeToggles(undefined)).toEqual(DEFAULT_TOGGLES);
    expect(mergeToggles({})).toEqual(DEFAULT_TOGGLES);
  });

  test("saved flips win, untouched keys keep defaults", () => {
    const merged = mergeToggles({ activeTrends: false, brokenTrends: true, trendsDefaultOffV1: true });
    expect(merged.activeTrends).toBe(false);
    expect(merged.brokenTrends).toBe(true);
    expect(merged.midpoints).toBe(DEFAULT_TOGGLES.midpoints);
    expect(merged.pnlQty).toBe(DEFAULT_TOGGLES.pnlQty);
  });

  test("full saved set round-trips", () => {
    const saved = { ...DEFAULT_TOGGLES, fvg: false, positions: false };
    expect(mergeToggles(saved)).toEqual(saved);
  });

  test("non-boolean values fall back to defaults", () => {
    const merged = mergeToggles({
      activeTrends: "off",
      fvg: 0,
      opens: null,
    } as never);
    expect(merged).toEqual(DEFAULT_TOGGLES);
  });
});

describe("applyTouchedToggles", () => {
  test("pre-restore flip rides over saved global set, others survive", () => {
    const saved = mergeToggles({
      opens: true,
      fvg: false,
      fvgInvalidated: false,
      midpoints: false,
      trendsDefaultOffV1: true,
    });
    const merged = applyTouchedToggles(saved, { opens: false });
    expect(merged.opens).toBe(false);
    expect(merged.fvg).toBe(false);
    expect(merged.midpoints).toBe(false);
    expect(selectedIndicatorGroups(merged)).toEqual([]);
  });
});

describe("selectedIndicatorGroups (lazy indicators)", () => {
  test("defaults select cheap groups only, trends off", () => {
    expect(DEFAULT_TOGGLES.activeTrends).toBe(false);
    expect(DEFAULT_TOGGLES.invalidatedTrends).toBe(false);
    expect(selectedIndicatorGroups(DEFAULT_TOGGLES)).toEqual([
      "fvg",
      "opens",
    ]);
  });

  test("pre-change saved prefs reset trends off once", () => {
    const merged = mergeToggles({
      activeTrends: true,
      brokenTrends: true,
      invalidatedTrends: true,
      fvg: false,
    });
    expect(merged.activeTrends).toBe(false);
    expect(merged.brokenTrends).toBe(false);
    expect(merged.invalidatedTrends).toBe(false);
    expect(merged.fvg).toBe(false);
    expect(merged.trendsDefaultOffV1).toBe(true);
    // Marker saved: an explicit trends-on choice persists.
    const explicit = mergeToggles({
      activeTrends: true,
      trendsDefaultOffV1: true,
    });
    expect(explicit.activeTrends).toBe(true);
  });

  test("all trend sub-toggles off drops the trends group", () => {
    const t = {
      ...DEFAULT_TOGGLES,
      activeTrends: false,
      brokenTrends: false,
      invalidatedTrends: false,
    };
    expect(selectedIndicatorGroups(t)).toEqual(["fvg", "opens"]);
  });

  test("one sub-toggle on keeps its group; overlays select nothing", () => {
    const t = {
      ...DEFAULT_TOGGLES,
      fvg: false,
      fvgInvalidated: true,
      activeTrends: false,
      brokenTrends: true,
      invalidatedTrends: false,
      opens: false,
      positions: true,
      pnlQty: true,
    };
    expect(selectedIndicatorGroups(t)).toEqual(["fvg", "trends"]);
    const none = {
      ...t,
      fvgInvalidated: false,
      brokenTrends: false,
      midpoints: true,
    };
    expect(selectedIndicatorGroups(none)).toEqual([]);
  });
});

describe("toggle defs one place (Epic 9.4)", () => {
  test("client def keys match server TOGGLE_KEYS", () => {
    expect(TOGGLE_DEFS.map((d) => d.key).sort()).toEqual(
      [...TOGGLE_KEYS].sort(),
    );
  });
  test("defaults derive from defs", () => {
    for (const d of TOGGLE_DEFS) expect(DEFAULT_TOGGLES[d.key]).toBe(d.default);
  });
});

describe("toggle placement (indicators only, Dec 25 2026)", () => {
  test("Indicators never carries Positions/P&L; Setups carries exactly them", () => {
    const indKeys = indicatorToggleDefs({ ...DEFAULT_TOGGLES, rsi: true }).map((d) => d.key);
    expect(indKeys).not.toContain("positions");
    expect(indKeys).not.toContain("pnlQty");
    expect(indKeys).toContain("rsiAvg");
    expect(
      indicatorToggleDefs(DEFAULT_TOGGLES).map((d) => d.key),
    ).not.toContain("rsiAvg");
    expect(setupToggleDefs().map((d) => d.key)).toEqual(["positions", "pnlQty"]);
  });
});
