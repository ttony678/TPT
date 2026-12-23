import { describe, expect, test } from "bun:test";
import { getDurableLastView, saveDurableLastView } from "./lastview";

const LTC = { symbol: "LTCUSDT", tf: "1d" };
const BTC = { symbol: "BTCUSDT", tf: "1d" };
const ETH = { symbol: "ETHUSDT", tf: "1d" };

describe("durable last view (close BTC, reopen BTC)", () => {
  test("exact repro: shadow prefs reseeds LTC, DB row restores BTC", async () => {
    // Durable Space DB still holds the pre-pick LTC row; the
    // shadow prefs.json copy starts at LTC too.
    let db = { ...LTC };
    let shadow = { ...LTC };
    const deps = {
      writeDb: async (v: typeof BTC) => {
        db = { ...v };
      },
      writeFile: async (v: typeof BTC) => {
        shadow = { ...v };
      },
    };
    // Tony picks BTC 1d, then closes the chart.
    await saveDurableLastView(BTC, deps);
    expect(db).toEqual(BTC);
    // Close/reopen: the shadow file is gone and reseeds from
    // the old snapshot shape, reading back LTC.
    shadow = { ...LTC };
    const reopened = await getDurableLastView({
      readDb: async () => ({ ...db }),
      readFile: async () => ({ ...shadow }),
      repairFile: async (v) => {
        shadow = { ...v };
      },
      fallback: ETH,
    });
    expect(reopened).toEqual(BTC);
    // The stale shadow copy is repaired, not left to win a
    // later seed/export.
    expect(shadow).toEqual(BTC);
  });

  test("shadow file write failure still reopens on the pick", async () => {
    let db = { ...LTC };
    await saveDurableLastView(BTC, {
      writeDb: async (v) => {
        db = { ...v };
      },
      writeFile: async () => {
        throw new Error("shadow fs gone");
      },
    });
    const reopened = await getDurableLastView({
      readDb: async () => ({ ...db }),
      readFile: async () => {
        throw new Error("shadow fs gone");
      },
      repairFile: async () => {
        throw new Error("shadow fs gone");
      },
      fallback: ETH,
    });
    expect(reopened).toEqual(BTC);
  });

  test("DB write failure claims nothing and leaves the file alone", async () => {
    let shadow = { ...LTC };
    await expect(
      saveDurableLastView(BTC, {
        writeDb: async () => {
          throw new Error("db down");
        },
        writeFile: async (v) => {
          shadow = { ...v };
        },
      }),
    ).rejects.toThrow("db down");
    expect(shadow).toEqual(LTC);
  });

  test("no DB row yet: file copy wins, fallback last", async () => {
    const fromFile = await getDurableLastView({
      readDb: async () => null,
      readFile: async () => ({ ...BTC }),
      repairFile: async () => {},
      fallback: ETH,
    });
    expect(fromFile).toEqual(BTC);
    const fromFallback = await getDurableLastView({
      readDb: async () => null,
      readFile: async () => {
        throw new Error("no file");
      },
      repairFile: async () => {},
      fallback: ETH,
    });
    expect(fromFallback).toEqual(ETH);
  });
});
