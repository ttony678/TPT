import { expect, test } from "bun:test";
import {
  type CacheRow,
  type CoreChartArgs,
  type CoreChartResult,
  loadChartWith,
} from "./chartload";

function harness(opts: { fail?: boolean } = {}) {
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
      favorites: ["BTCUSDT"],
      precision: 2,
    }) satisfies CoreChartResult;
  return {
    calls,
    state,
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
