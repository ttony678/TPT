// Epic 9.3/9.4: shapes.ts is the one definition of each wire
// shape; the toggle key list here and TOGGLE_DEFS in client
// prefs.ts are the two halves of adding a checkbox, pinned
// equal so neither can drift.
import { describe, expect, test } from "bun:test";
import { chartResponseSchema, TOGGLE_KEYS, togglesSchema } from "./shapes";

describe("toggle keys one place (9.4)", () => {
  // Client/server list parity is pinned in client prefs.test.ts
  // (server tsconfig rootDir cannot import client code).

  test("partial save from an old tab parses (missing new key)", () => {
    const oldTab = { midpoints: false, fvg: true };
    expect(togglesSchema.partial().parse(oldTab)).toEqual(oldTab);
  });

  test("full set parses; non-boolean rejected", () => {
    const full = Object.fromEntries(TOGGLE_KEYS.map((k) => [k, true]));
    expect(togglesSchema.parse(full)).toEqual(full as never);
    expect(() =>
      togglesSchema.parse({ ...full, rsi: "yes" }),
    ).toThrow();
  });
});

describe("chart response shape (9.3)", () => {
  test("minimal core payload parses, favorites absent", () => {
    const payload = {
      symbol: "ETHUSDT",
      tf: "1d" as const,
      dataset: {
        data: [{ time: "2026-12-01", open: 1, high: 2, low: 0.5, close: 1.5 }],
        fvg: [],
        lines: [],
        opens: [],
        color: "#fff",
        computedIndicators: ["fvg", "opens"] as const,
        barKey: "k",
      },
      theme: { up: { hex: "#0f0", opacity: 1 } },
      precision: 2,
      asOf: "2026-12-25T00:00:00Z",
      stale: false,
      error: null,
    };
    expect(JSON.stringify(chartResponseSchema.parse(payload))).toBe(
      JSON.stringify(payload),
    );
  });
});
