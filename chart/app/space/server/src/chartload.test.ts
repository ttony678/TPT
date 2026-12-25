import { expect, test } from "bun:test";
import {
  type CacheRow,
  type CoreChartArgs,
  type CoreChartResult,
  loadChartWith,
} from "./chartload";

function harness(opts: { fail?: boolean; legacyCore?: boolean } = {}) {
  let row: CacheRow | null = null;
  const calls: CoreChartArgs[] = [];
  const state = { fail: opts.fail ?? false, fresh: true };
  const result = (groups: string[]): CoreChartResult =>
    ({
      dataset: {
        data: [{ time: 1, open: 1, high: 2, low: 1, close: 2 }],
        fvg: groups.includes("fvg")
          ? [{ start: 1, end: 1, lo: 1, hi: 2, bull: true, mitigated: false }]
          : [],
        lines: [],
        opens: [],
        color: "#fff",
        computedIndicators: groups as ("fvg" | "trends" | "opens")[],
        barKey: "k1",
      },
      theme: { text: { hex: "#fff", opacity: 1 } },
      ...(opts.legacyCore ? { favorites: ["BTCUSDT"] } : {}),
      precision: 2,
    }) satisfies CoreChartResult;
  return {
    calls,
    state,
    written: () => (row ? JSON.parse(row.payload) : null),
    seed: (payload: string) => {
      row = { payload, asOfMs: Date.now(), fresh: true };
    },
    deps: {
      readCache: async () => (row ? { ...row, fresh: state.fresh } : null),
      writeCache: async (_key: string, payload: string) => {
        row = { payload, asOfMs: Date.now(), fresh: true };
      },
      runCore: async (args: CoreChartArgs) => {
        calls.push(args);
        if (state.fail) throw new Error("urllib.error.HTTPError: 403");
        return result(args.indicators);
      },
    },
  };
}
const btc = { symbol: "BTCUSDT", tf: "1d" as const };

test("fresh cache serves without a core run", async () => {
  const h = harness();
  await loadChartWith(h.deps, btc);
  const again = await loadChartWith(h.deps, btc);
  expect(h.calls.length).toBe(1);
  expect(again.stale).toBe(false);
});

test("pre-theme-rev cache refetches once, then serves fresh", async () => {
  const h = harness();
  // Payload cached before the Dec 24 2026 line_1d blue change:
  // period-fresh, but its theme/color are the old white.
  h.seed(
    JSON.stringify({
      dataset: {
        data: [{ time: 1, open: 1, high: 2, low: 1, close: 2 }],
        fvg: [],
        lines: [],
        opens: [],
        color: "rgba(255,255,255,0.9)",
        computedIndicators: ["fvg", "trends", "opens"],
        barKey: "k1",
      },
      theme: { line_1d: { hex: "#ffffff", opacity: 0.9 } },
      favorites: ["BTCUSDT"],
      precision: 2,
    }),
  );
  const got = await loadChartWith(h.deps, btc);
  expect(h.calls.length).toBe(1);
  expect(got.stale).toBe(false);
  await loadChartWith(h.deps, btc);
  expect(h.calls.length).toBe(1);
});

test("toggle-on computes only the missing group from cached bars", async () => {
  const h = harness();
  await loadChartWith(h.deps, { ...btc, indicators: ["opens"] });
  const got = await loadChartWith(h.deps, {
    ...btc,
    indicators: ["fvg", "opens"],
  });
  expect(h.calls[1]?.indicators).toEqual(["fvg"]);
  expect(h.calls[1]?.rows?.length).toBe(1);
  expect(got.dataset.fvg.length).toBe(1);
});

test("feed down serves the old payload labeled stale", async () => {
  const h = harness();
  await loadChartWith(h.deps, btc);
  h.state.fresh = false;
  h.state.fail = true;
  const got = await loadChartWith(h.deps, btc);
  expect(got.stale).toBe(true);
  expect(got.error).toBe("Bitunix refused the request (403).");
  expect(got.dataset.data.length).toBe(1);
});

test("feed down with no cache fails, never invents bars", async () => {
  const h = harness({ fail: true });
  await expect(loadChartWith(h.deps, btc)).rejects.toThrow("403");
});

// The cache row is shared by every user (Epic 3.1): a per-user
// list must never get in, or come back out of an old row.
test("legacy core favorites are never cached or returned", async () => {
  const h = harness({ legacyCore: true });
  const first = await loadChartWith(h.deps, { ...btc, indicators: ["opens"] });
  expect(first).not.toHaveProperty("favorites");
  expect(h.written()).toHaveProperty("dataset");
  expect(h.written()).not.toHaveProperty("favorites");
  // The toggle-on merge is the other cache write.
  const toggled = await loadChartWith(h.deps, {
    ...btc,
    indicators: ["fvg", "opens"],
  });
  expect(h.calls.length).toBe(2);
  expect(h.written().dataset.computedIndicators).toEqual(["fvg", "opens"]);
  expect(toggled).not.toHaveProperty("favorites");
  expect(h.written()).not.toHaveProperty("favorites");
});

test("cached row with old favorites still serves, without them", async () => {
  const h = harness();
  await loadChartWith(h.deps, btc);
  h.seed(JSON.stringify({ ...h.written(), favorites: ["BTCUSDT"] }));
  const got = await loadChartWith(h.deps, btc);
  expect(h.calls.length).toBe(1);
  expect(got.stale).toBe(false);
  expect(got).not.toHaveProperty("favorites");
  // Feed down serves the same row stale, also without them.
  h.state.fresh = false;
  h.state.fail = true;
  const stale = await loadChartWith(h.deps, btc);
  expect(stale.stale).toBe(true);
  expect(stale).not.toHaveProperty("favorites");
});
