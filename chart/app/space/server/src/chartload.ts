// Chart load rules shared by both chart servers: the Space
// (actions.ts) and the hosted app (NomsOps apps/chart, which
// syncs this file verbatim). Decides cache hit vs toggle-on
// compute vs full fetch vs stale serve; storage and the core
// engine call are injected, so neither server forks the rules.
import { z } from "@hatch/space-sdk";
import { datasetSchema, LIMIT, themeSchema, tfSchema } from "./shapes";
import { friendlyUpstreamError } from "./upstream-error";

export type CacheRow = { payload: string; asOfMs: number; fresh: boolean };
type Group3 = "fvg" | "trends" | "opens";
export type CoreChartArgs = {
  symbol: string;
  tf: z.infer<typeof tfSchema>;
  limit: number;
  indicators: Group3[];
  rows?: z.infer<typeof datasetSchema>["data"];
};
export type CoreChartResult = {
  dataset: z.infer<typeof datasetSchema>;
  theme: z.infer<typeof themeSchema>;
  // A legacy core may still send this. Never stored, never
  // returned: the cache row is shared by every user, so it must
  // never carry a per-user list.
  favorites?: string[];
  precision: number;
};
export type ChartLoadDeps = {
  readCache: (
    key: string,
    tf: z.infer<typeof tfSchema>,
  ) => Promise<CacheRow | null>;
  writeCache: (key: string, payload: string) => Promise<void>;
  runCore: (args: CoreChartArgs) => Promise<CoreChartResult>;
};

// Cached payloads carry the theme + dataset color from fetch
// time, so a theme change (Dec 24 2026: line_1d white -> blue)
// would keep serving the old color until the bar rolls. Bump
// this on any theme.json change: pre-bump payloads read as
// legacy, refetch once, and rewrite at the new rev.
const CACHE_THEME_REV = 1;

export type ChartArgs = {
  symbol: string;
  tf: z.infer<typeof tfSchema>;
  force?: boolean;
  indicators?: ("fvg" | "trends" | "opens")[];
};
export async function loadChartWith(
  deps: ChartLoadDeps,
  args: ChartArgs,
) {
  const key = `${args.symbol}:${args.tf}`;
  const cached = await deps.readCache(key, args.tf);
  // Lazy indicators: selected groups only. The cache row
  // (one per symbol+tf, period-current) records which
  // groups were computed for its barKey; a superset hit
  // serves stripped to the selection with no core run, a
  // missing group computes from the cached bars alone
  // (toggle-on), and a new bar (cache no longer fresh)
  // refetches candles computing only the selection.
  const ALL_GROUPS = ["fvg", "trends", "opens"] as const;
  type Group = (typeof ALL_GROUPS)[number];
  const selected: Group[] = args.indicators
    ? ALL_GROUPS.filter((g) => args.indicators?.includes(g))
    : ["fvg", "opens"];
  type Dataset = z.infer<typeof datasetSchema>;
  const computedOf = (ds: Dataset): Group[] =>
    ds.computedIndicators
      ? ALL_GROUPS.filter((g) => ds.computedIndicators?.includes(g))
      : [...ALL_GROUPS]; // pre-lazy payload: all computed
  const stripTo = (ds: Dataset, groups: Group[]): Dataset => ({
    ...ds,
    fvg: groups.includes("fvg") ? ds.fvg : [],
    lines: groups.includes("trends") ? ds.lines : [],
    opens: groups.includes("opens") ? ds.opens : [],
    computedIndicators: groups,
  });
  const mergeGroups = (base: Dataset, extra: Dataset): Dataset => {
    const union = ALL_GROUPS.filter(
      (g) =>
        computedOf(base).includes(g) || computedOf(extra).includes(g),
    );
    return {
      ...base,
      fvg: computedOf(extra).includes("fvg") ? extra.fvg : base.fvg,
      lines: computedOf(extra).includes("trends")
        ? extra.lines
        : base.lines,
      opens: computedOf(extra).includes("opens")
        ? extra.opens
        : base.opens,
      computedIndicators: union,
      barKey: base.barKey ?? extra.barKey,
    };
  };
  const parseCached = () => {
    if (!cached) return null;
    try {
      const parsed = JSON.parse(cached.payload) as {
        dataset?: Dataset;
        theme?: z.infer<typeof themeSchema>;
        precision?: number;
        themeRev?: number;
      };
      if (!parsed.dataset || !parsed.theme) return null;
      // Rows cached before Epic 3.1 also hold favorites; the
      // explicit fields below leave them behind.
      const lastClose =
        parsed.dataset.data[parsed.dataset.data.length - 1]?.close;
      const precision =
        typeof parsed.precision === "number"
          ? parsed.precision
          : lastClose && lastClose > 0
            ? Math.max(
                2,
                Math.min(10, Math.ceil(-Math.log10(lastClose)) + 3),
              )
            : 2;
      return {
        dataset: parsed.dataset,
        theme: parsed.theme,
        precision,
        legacy:
          typeof parsed.precision !== "number" ||
          parsed.themeRev !== CACHE_THEME_REV,
        asOf: new Date(cached.asOfMs).toISOString(),
      };
    } catch {
      return null;
    }
  };
  // Shared across users: never add a per-user field here.
  const putCache = async (payload: {
    dataset: Dataset;
    theme: z.infer<typeof themeSchema>;
    precision: number;
  }) => {
    try {
      await deps.writeCache(
        key,
        JSON.stringify({ ...payload, themeRev: CACHE_THEME_REV }),
      );
    } catch {
      // Cache is regenerable; a failed write never fails the
      // chart on screen.
    }
  };
  // Period-current cache serves without re-running core;
  // freshness + contiguity are judged in chart_store.py.
  if (!args.force && cached?.fresh) {
    const hit = parseCached();
    if (hit && !hit.legacy) {
      const missing = selected.filter(
        (g) => !computedOf(hit.dataset).includes(g),
      );
      if (missing.length === 0) {
        const { legacy: _legacy, ...rest } = hit;
        return {
          symbol: args.symbol,
          tf: args.tf,
          ...rest,
          dataset: stripTo(hit.dataset, selected),
          stale: false,
          error: null,
        };
      }
      // Toggle-on inside the period: compute only the
      // missing group(s) from cached bars, merge, and
      // cache the union so the next flip is a hit.
      try {
        const extra = await deps.runCore({
            symbol: args.symbol,
            tf: args.tf,
            limit: LIMIT,
            indicators: missing,
            rows: hit.dataset.data,
          },
        );
        if (
          hit.dataset.barKey &&
          extra.dataset.barKey !== hit.dataset.barKey
        ) {
          throw new Error("bar rolled during toggle-on compute");
        }
        const merged = mergeGroups(hit.dataset, extra.dataset);
        await putCache({
          dataset: merged,
          theme: hit.theme,
          precision: hit.precision,
        });
        const { legacy: _legacy, ...rest } = hit;
        return {
          symbol: args.symbol,
          tf: args.tf,
          ...rest,
          dataset: stripTo(merged, selected),
          stale: false,
          error: null,
        };
      } catch {
        // Missing group stays empty under the stale label
        // below via the full-fetch path; never invented.
      }
    }
  }
  try {
    const { dataset, theme, precision } = await deps.runCore({
      symbol: args.symbol,
      tf: args.tf,
      limit: LIMIT,
      indicators: selected,
    });
    const asOf = new Date();
    // Same closed bar as the cache row: keep already-
    // computed unselected groups in storage (toggle back
    // on stays a hit); a new barKey discards them.
    const hit = parseCached();
    const stored =
      hit &&
      hit.dataset.barKey &&
      dataset.barKey === hit.dataset.barKey
        ? mergeGroups(dataset, hit.dataset)
        : dataset;
    await putCache({ dataset: stored, theme, precision });
    return {
      symbol: args.symbol,
      tf: args.tf,
      dataset: stripTo(dataset, selected),
      theme,
      precision,
      asOf: asOf.toISOString(),
      stale: false,
      error: null,
    };
  } catch (e) {
    const hit = parseCached();
    if (hit) {
      const { legacy: _legacy, ...rest } = hit;
      const available = selected.filter((g) =>
        computedOf(hit.dataset).includes(g),
      );
      return {
        symbol: args.symbol,
        tf: args.tf,
        ...rest,
        dataset: stripTo(hit.dataset, available),
        stale: true,
        // Plain words only (Dec 20 2026 screenshot): the
        // raw urllib exception never reaches the chart;
        // the stale cache stays up under a banner.
        error: friendlyUpstreamError(e),
      };
    }
    throw new Error(
      friendlyUpstreamError(
        e,
        `Couldn't load ${args.symbol} ${args.tf}.`,
      ),
    );
  }
}
