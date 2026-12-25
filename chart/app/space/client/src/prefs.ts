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
  // RSI lower pane + its 14-period average (Tony Dec 24
  // 2026, backlog R2/R3): RSI off by default; Avg defaults
  // on so turning RSI on shows both lines, its checkbox is
  // hidden unless RSI is checked, and its state remembers
  // across RSI off/on. Both compute client-side (rsi.ts),
  // never a server indicator group.
  rsi: boolean;
  rsiAvg: boolean;
  // One-time trends-off default migration marker (Dec 21
  // 2026), saved with the set on the next flip.
  trendsDefaultOffV1: boolean;
}

export const DEFAULT_TOGGLES: Toggles = {
  midpoints: true,
  opens: true,
  fvg: true,
  fvgInvalidated: true,
  activeTrends: false, // trends off by default (Dec 21 2026)
  brokenTrends: false,
  invalidatedTrends: false,
  positions: true,
  pnlQty: false, // emotional control: P&L/qty hidden by default
  rsi: false, // RSI pane off by default (backlog R2)
  rsiAvg: true, // Avg shows with RSI until unchecked (R3)
  trendsDefaultOffV1: true,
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
  // Pre-change saves carry no marker and their trend toggles
  // may only be the old default riding along on an unrelated
  // flip: reset trends off once. The marker rides the next
  // flip save, so turning trends back on then persists.
  if (saved.trendsDefaultOffV1 !== true) {
    merged.activeTrends = false;
    merged.brokenTrends = false;
    merged.invalidatedTrends = false;
    merged.trendsDefaultOffV1 = true;
  }
  return merged;
}

// A flip made before the saved global set restores must not
// save a defaults-based full set over it (that silently reset
// every other toggle, Opens included). Touched keys ride over
// the restored set; the merged set is what saves.
export function applyTouchedToggles(
  restored: Toggles,
  touched: Partial<Toggles>,
): Toggles {
  return { ...restored, ...touched };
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
