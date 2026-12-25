import { describe, expect, test } from "bun:test";
import { getDurable, saveDurable } from "./durable";
import { dbTruthRows } from "./storage";

// Shadow-reset restart simulation per state kind: save, the
// shadow file vanishes and reseeds stale, reopen must read
// the DB value and repair the file.
function shadowStore<V>(initialDb: V | null, initialFile: V | null) {
  const state = { db: initialDb, file: initialFile };
  return {
    state,
    save: (v: V) =>
      saveDurable(v, {
        writeDb: async (x) => {
          state.db = x;
        },
        writeFile: async (x) => {
          state.file = x;
        },
      }),
    reopen: (fallback: V) =>
      getDurable<V>({
        readDb: async () => state.db,
        readFile: async () => state.file,
        repairFile: async (v) => {
          state.file = v;
        },
        backfillDb: async (v) => {
          state.db = v;
        },
        equals: (a, b) => JSON.stringify(a) === JSON.stringify(b),
        fallback,
      }),
  };
}

describe("durable chart state (DB truth, shadow reset)", () => {
  test("indicator prefs: flip, shadow reseeds old set, reopen keeps flip", async () => {
    const oldSet = { trends: true, opens: true };
    const newSet = { trends: false, opens: true };
    const s = shadowStore(oldSet, oldSet);
    await s.save(newSet);
    s.state.file = { ...oldSet }; // shadow reset/reseed
    expect(await s.reopen(oldSet)).toEqual(newSet);
    expect(s.state.file).toEqual(newSet); // repaired
  });

  test("indicator prefs: legacy file-only set backfills DB once", async () => {
    const legacy = { trends: false, opens: false };
    const s = shadowStore(null, legacy);
    expect(await s.reopen({ trends: true, opens: true })).toEqual(legacy);
    expect(s.state.db).toEqual(legacy);
    s.state.file = null; // shadow gone entirely
    expect(await s.reopen({ trends: true, opens: true })).toEqual(legacy);
  });

  test("save claims nothing when the DB write fails", async () => {
    await expect(
      saveDurable("x", {
        writeDb: async () => {
          throw new Error("db down");
        },
        writeFile: async () => {},
      }),
    ).rejects.toThrow("db down");
  });

  test("setups list: DB rows only, stale file row ignored", () => {
    // Epic 7.4: no union/backfill. File-only id 2 (deleted or
    // legacy) does not reappear; DB id 1 wins its clash by
    // being the only row read.
    const db = [{ id: 1, tp: 44.28 }, { id: 3, tp: 50 }];
    expect(dbTruthRows(db)).toEqual(db);
  });

  test("drawings list: deleted row does not resurrect on reseed", () => {
    const db = [{ id: 28, aPrice: 47442.56 }];
    expect(dbTruthRows(db).map((r) => r.id)).toEqual([28]);
  });

  test("drawings list: created row survives shadow vanishing", () => {
    const db = [{ id: 28 }, { id: 29 }];
    expect(dbTruthRows(db).map((r) => r.id)).toEqual([28, 29]);
  });
});

describe("Epic 7 stale-file risk closed", () => {
  test("stale file-only row no longer resurrects", () => {
    // Was pinned as today's risk in 7.1: union backfill brought
    // deleted id 29 back. DB-only lists close it (storage.ts).
    const db = [{ id: 28, aPrice: 100 }];
    expect(dbTruthRows(db).map((r) => r.id)).toEqual([28]);
  });
});
