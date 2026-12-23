import { describe, expect, test } from "bun:test";
import { startupIndicatorGroups } from "./startup";

// The startup chart must compute exactly the groups the
// client seeds its query key with (prefs.ts mergeToggles +
// selectedIndicatorGroups), or the seeded payload lands under
// a key the chart query never reads and startup refetches.
describe("startup indicator groups", () => {
  test("no saved prefs: core defaults fvg+opens, trends off", () => {
    expect(startupIndicatorGroups(null)).toEqual(["fvg", "opens"]);
  });

  test("pre-migration save: trend toggles reset off once", () => {
    expect(
      startupIndicatorGroups({ activeTrends: true, fvg: true, opens: true }),
    ).toEqual(["fvg", "opens"]);
  });

  test("migration marker set: trends on selects the group, order kept", () => {
    expect(
      startupIndicatorGroups({
        trendsDefaultOffV1: true,
        brokenTrends: true,
        fvg: true,
        opens: true,
      }),
    ).toEqual(["fvg", "trends", "opens"]);
  });

  test("sub-toggle alone selects its group", () => {
    expect(
      startupIndicatorGroups({ fvg: false, fvgInvalidated: true, opens: false }),
    ).toEqual(["fvg"]);
  });

  test("everything off: no server groups", () => {
    expect(
      startupIndicatorGroups({
        fvg: false,
        fvgInvalidated: false,
        opens: false,
        trendsDefaultOffV1: true,
      }),
    ).toEqual([]);
  });
});
