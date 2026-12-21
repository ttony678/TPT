import { describe, expect, test } from "bun:test";
import { DEFAULT_TOGGLES, mergeToggles } from "./prefs";

describe("mergeToggles", () => {
  test("no saved prefs = core defaults", () => {
    expect(mergeToggles(null)).toEqual(DEFAULT_TOGGLES);
    expect(mergeToggles(undefined)).toEqual(DEFAULT_TOGGLES);
    expect(mergeToggles({})).toEqual(DEFAULT_TOGGLES);
  });

  test("saved flips win, untouched keys keep defaults", () => {
    const merged = mergeToggles({ activeTrends: false, brokenTrends: true });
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
