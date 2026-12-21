import { describe, expect, test } from "bun:test";
import {
  fmtSetupDate,
  fmtTpPct,
  groupSetups,
  setupsForTicker,
  setupMatchesTicker,
  statusLabel,
  type TptSetupRow,
} from "./manage";

const row = (over: Partial<TptSetupRow>): TptSetupRow => ({
  id: "x",
  symbol: "LTCUSDT",
  chartSymbol: "LTCUSDT",
  status: "watching",
  createdAt: "2026-12-19T20:58:06-08:00",
  ...over,
});

describe("setupMatchesTicker", () => {
  test("crypto verbatim, MES1! matches TPT MES", () => {
    expect(setupMatchesTicker(row({}), "LTCUSDT")).toBe(true);
    expect(setupMatchesTicker(row({}), "BTCUSDT")).toBe(false);
    expect(
      setupMatchesTicker(row({ symbol: "MES", chartSymbol: null }), "MES1!"),
    ).toBe(true);
    expect(
      setupMatchesTicker(row({ symbol: "MES", chartSymbol: "MES" }), "MES1!"),
    ).toBe(true);
  });
});

describe("setupsForTicker / groupSetups", () => {
  const setups = [
    row({ id: "ltc-watch", status: "watching" }),
    row({ id: "btc-watch", symbol: "BTCUSDT", chartSymbol: "BTCUSDT" }),
    row({
      id: "ltc-live",
      status: "in_trade",
      createdAt: "2026-12-18T00:00:00-08:00",
    }),
    row({ id: "ltc-retry", status: "trigger_retry" }),
    row({
      id: "eth-watch",
      symbol: "ETHUSDT",
      chartSymbol: "ETHUSDT",
      createdAt: "2026-12-20T00:00:00-08:00",
    }),
  ];

  test("this ticker: live, retry, watching", () => {
    expect(setupsForTicker(setups, "LTCUSDT").map((s) => s.id)).toEqual([
      "ltc-live",
      "ltc-retry",
      "ltc-watch",
    ]);
    expect(setupsForTicker(setups, "XRPUSDT")).toEqual([]);
  });

  test("all: current ticker first, then alphabetical", () => {
    const groups = groupSetups(setups, "ETHUSDT");
    expect(groups.map((g) => g.ticker)).toEqual([
      "ETHUSDT",
      "BTCUSDT",
      "LTCUSDT",
    ]);
    expect(groups[2]?.setups.map((s) => s.id)).toEqual([
      "ltc-live",
      "ltc-retry",
      "ltc-watch",
    ]);
  });
});

describe("labels", () => {
  test("status + tp pct + dates", () => {
    expect(statusLabel("in_trade")).toBe("Live");
    expect(statusLabel("watching")).toBe("Watching");
    expect(statusLabel("trigger_retry")).toBe("Retry");
    expect(fmtTpPct(2.906)).toBe("+2.9%");
    expect(fmtTpPct(-1.24)).toBe("-1.2%");
    expect(fmtTpPct(null)).toBeNull();
    const now = new Date("2026-12-20T18:00:00-08:00");
    expect(fmtSetupDate("2026-12-19T20:58:06-08:00", now)).toBe("Dec 19");
    expect(fmtSetupDate("2027-01-02T20:58:06-08:00", now)).toBe("Jan 2, 2027");
    expect(fmtSetupDate(null, now)).toBeNull();
    expect(fmtSetupDate("junk", now)).toBeNull();
  });
});

import {
  MIRROR_STALE_AFTER_MS,
  mirrorFreshness,
  mirrorFreshnessLabel,
} from "./manage";

describe("mirrorFreshness", () => {
  const now = new Date("2026-12-20T21:31:00-08:00");
  const hash = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2";

  test("files are fresh, none is stale", () => {
    expect(
      mirrorFreshness(
        { source: "files", generatedAt: null, sourceHash: null },
        now,
      ).stale,
    ).toBe(false);
    expect(
      mirrorFreshness(
        { source: "none", generatedAt: null, sourceHash: null },
        now,
      ),
    ).toMatchObject({ stale: true, reason: "none" });
  });

  test("mirror within 35 minutes is fresh with short hash", () => {
    const fresh = mirrorFreshness(
      {
        source: "mirror",
        generatedAt: "2026-12-20T21:01:00-08:00",
        sourceHash: hash,
      },
      now,
    );
    expect(fresh.stale).toBe(false);
    expect(fresh.hashShort).toBe("a1b2c3d4");
    expect(fresh.ageMs).toBe(30 * 60 * 1000);
  });

  test("mirror older than 35 minutes is stale by age", () => {
    const old = new Date(now.getTime() - MIRROR_STALE_AFTER_MS - 1);
    expect(
      mirrorFreshness(
        {
          source: "mirror",
          generatedAt: old.toISOString(),
          sourceHash: hash,
        },
        now,
      ),
    ).toMatchObject({ stale: true, reason: "age" });
    const edge = new Date(now.getTime() - MIRROR_STALE_AFTER_MS);
    expect(
      mirrorFreshness(
        {
          source: "mirror",
          generatedAt: edge.toISOString(),
          sourceHash: hash,
        },
        now,
      ).stale,
    ).toBe(false);
  });

  test("missing hash or generatedAt is stale unknown, never fresh", () => {
    for (const input of [
      { source: "mirror" as const, generatedAt: null, sourceHash: hash },
      {
        source: "mirror" as const,
        generatedAt: "2026-12-20T21:30:00-08:00",
        sourceHash: null,
      },
      { source: "mirror" as const, generatedAt: "junk", sourceHash: hash },
      { source: "mirror" as const, generatedAt: null, sourceHash: null },
    ]) {
      expect(mirrorFreshness(input, now)).toMatchObject({
        stale: true,
        reason: "unknown",
      });
    }
  });

  test("future generatedAt (clock skew) is not stale", () => {
    expect(
      mirrorFreshness(
        {
          source: "mirror",
          generatedAt: "2026-12-20T21:40:00-08:00",
          sourceHash: hash,
        },
        now,
      ).stale,
    ).toBe(false);
  });

  test("label leads with STALE and carries the short hash", () => {
    const stale = mirrorFreshnessLabel(
      {
        source: "mirror",
        generatedAt: "2026-12-20T20:01:00-08:00",
        sourceHash: hash,
        asOf: "2026-12-20T20:02:00-08:00",
      },
      now,
    );
    expect(stale.startsWith("STALE mirrored ")).toBe(true);
    expect(stale.endsWith("· a1b2c3d4")).toBe(true);
    expect(
      mirrorFreshnessLabel(
        {
          source: "mirror",
          generatedAt: null,
          sourceHash: null,
          asOf: "2026-12-20T20:02:00-08:00",
        },
        now,
      ),
    ).toBe("STALE mirrored (unknown age)");
    const fresh = mirrorFreshnessLabel(
      {
        source: "mirror",
        generatedAt: "2026-12-20T21:21:00-08:00",
        sourceHash: hash,
        asOf: "2026-12-20T21:21:30-08:00",
      },
      now,
    );
    expect(fresh.startsWith("mirrored ")).toBe(true);
    expect(fresh.includes("STALE")).toBe(false);
  });
});

import {
  epochToLogical,
  isImportedLiveDuplicate,
  overlayBadgeText,
  overlayRowsForTicker,
  type TptOverlay,
} from "./manage";

const overlay = (over: Partial<TptOverlay>): TptOverlay => ({
  state: "watching",
  status: "watching",
  direction: "long",
  timeframe: "1d",
  entryKind: "line_limit",
  entryPrice: 41.84,
  entryLine: [
    { time: 1764892800, price: 31.16 },
    { time: 1766016000, price: 40.12 },
  ],
  bufferPct: 0.3,
  tp: 43.9,
  sl: null,
  exitPrice: null,
  exitLine: null,
  exitTimeframe: "1d",
  ...over,
});

describe("automatic TPT overlay", () => {
  test("rows for ticker keep live first, drop overlay-less rows", () => {
    const rows = [
      { ...row({ id: "watch" }), overlay: overlay({}) },
      {
        ...row({ id: "live", status: "in_trade" }),
        overlay: overlay({ state: "live", status: "in_trade" }),
      },
      { ...row({ id: "legacy" }), overlay: null },
      {
        ...row({ id: "btc", symbol: "BTCUSDT", chartSymbol: "BTCUSDT" }),
        overlay: overlay({}),
      },
    ];
    expect(overlayRowsForTicker(rows, "LTCUSDT").map((r) => r.id)).toEqual([
      "live",
      "watch",
    ]);
  });

  test("badge: watching/retry labeled, live ray speaks, no pnl/qty", () => {
    expect(overlayBadgeText(overlay({}))).toBe("👁 WATCHING LONG 1d");
    expect(
      overlayBadgeText(overlay({ status: "trigger_retry" })),
    ).toBe("👁 RETRY LONG 1d");
    expect(
      overlayBadgeText(
        overlay({ state: "live", status: "in_trade", entryPrice: 42.66 }),
      ),
    ).toBeNull();
    expect(
      overlayBadgeText(
        overlay({ state: "live", status: "in_trade", entryPrice: null }),
      ),
    ).toBe("LIVE LONG 1d");
  });

  test("epochToLogical extrapolates instead of clamping", () => {
    const epochs = [1000, 2000, 3000];
    expect(epochToLogical(epochs, 500)).toBe(-0.5);
    expect(epochToLogical(epochs, 1500)).toBe(0.5);
    expect(epochToLogical(epochs, 4000)).toBe(3);
    expect(epochToLogical([], 4000)).toBe(0);
  });

  test("manual live copy of an imported live setup is a duplicate", () => {
    const live = overlay({
      state: "live",
      status: "in_trade",
      entryPrice: 42.66,
      tp: 43.9,
    });
    const local = {
      status: "live",
      direction: "long",
      entryPrice: 42.66,
      tp: 43.9,
    };
    expect(isImportedLiveDuplicate(local, [live])).toBe(true);
    expect(
      isImportedLiveDuplicate({ ...local, entryPrice: 42.0 }, [live]),
    ).toBe(false);
    expect(
      isImportedLiveDuplicate({ ...local, status: "watching" }, [live]),
    ).toBe(false);
  });
});
