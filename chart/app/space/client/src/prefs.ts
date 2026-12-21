// Indicator toggle prefs (Tony Dec 20 2026): defaults stay the
// core defaults; once Tony flips a toggle the full set saves
// server-side (indicator_prefs singleton, like last_view) and
// restores on open, so e.g. Trends off stays off across
// restarts and devices. Space wrapper concern; core static
// HTML resets toggles per render, core sync pending.
export interface Toggles {
  midpoints: boolean;
  opens: boolean;
  fvg: boolean;
  fvgInvalidated: boolean;
  activeTrends: boolean;
  brokenTrends: boolean;
  invalidatedTrends: boolean;
  positions: boolean;
  pnlQty: boolean;
}

export const DEFAULT_TOGGLES: Toggles = {
  midpoints: true,
  opens: true,
  fvg: true,
  fvgInvalidated: true,
  activeTrends: true,
  brokenTrends: false,
  invalidatedTrends: true,
  positions: true,
  pnlQty: false, // emotional control: P&L/qty hidden by default
};

// Saved prefs merge over the defaults key by key: a toggle
// added after the save (or a corrupt/missing value) falls back
// to its default instead of breaking the restore.
export function mergeToggles(
  saved: Partial<Record<keyof Toggles, unknown>> | null | undefined,
): Toggles {
  const merged = { ...DEFAULT_TOGGLES };
  if (!saved) return merged;
  for (const key of Object.keys(DEFAULT_TOGGLES) as (keyof Toggles)[]) {
    const value = saved[key];
    if (typeof value === "boolean") merged[key] = value;
  }
  return merged;
}

// Lazy indicators (Tony Dec 20 2026): server-computed groups
// behind the toggles. Sub-toggles share a group (FVG
// invalidated paints a subset of fvg; broken/invalidated
// trends paint subsets of trends), so any sub-toggle on
// selects the group once. Midpoints compute client-side from
// the bars; positions/P&L are overlays, not indicators.
export type IndicatorGroup = "fvg" | "trends" | "opens";
export const INDICATOR_GROUPS: IndicatorGroup[] = [
  "fvg",
  "trends",
  "opens",
];

export function selectedIndicatorGroups(t: Toggles): IndicatorGroup[] {
  const selected: IndicatorGroup[] = [];
  if (t.fvg || t.fvgInvalidated) selected.push("fvg");
  if (t.activeTrends || t.brokenTrends || t.invalidatedTrends)
    selected.push("trends");
  if (t.opens) selected.push("opens");
  return selected;
}
