// Startup batch helpers (Tony Dec 22 2026 double-load fix):
// getStartup computes the restored view's chart server-side,
// so it must select exactly the indicator groups the client
// query key will ask for. This mirrors client prefs.ts
// mergeToggles defaults + the trends-off migration and
// selectedIndicatorGroups ordering (fvg, trends, opens);
// startup.test.ts pins the cases, prefs.test.ts the client.
export type StartupToggles = {
  fvg?: boolean;
  fvgInvalidated?: boolean;
  activeTrends?: boolean;
  brokenTrends?: boolean;
  invalidatedTrends?: boolean;
  opens?: boolean;
  trendsDefaultOffV1?: boolean;
};

export function startupIndicatorGroups(
  toggles: StartupToggles | null,
): ("fvg" | "trends" | "opens")[] {
  const groups: ("fvg" | "trends" | "opens")[] = [];
  if ((toggles?.fvg ?? true) || (toggles?.fvgInvalidated ?? true))
    groups.push("fvg");
  if (
    toggles?.trendsDefaultOffV1 === true &&
    (toggles.activeTrends || toggles.brokenTrends || toggles.invalidatedTrends)
  )
    groups.push("trends");
  if (toggles?.opens ?? true) groups.push("opens");
  return groups;
}
