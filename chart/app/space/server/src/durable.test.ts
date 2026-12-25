import { describe, expect, test } from "bun:test";
import { getDurable, mergeDurableRows, saveDurable } from "./durable";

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

  test("setups list: DB wins clash, file-only legacy backfills", () => {
    const db = [{ id: 1, tp: 44.28 }, { id: 3, tp: 50 }];
    const file = [{ id: 1, tp: 43.9 }, { id: 2, tp: 10 }];
    const { rows, fileOnly } = mergeDurableRows(file, db);
    expect(rows).toEqual([
      { id: 1, tp: 44.28 },
      { id: 2, tp: 10 },
      { id: 3, tp: 50 },
    ]);
    expect(fileOnly).toEqual([{ id: 2, tp: 10 }]);
  });

  test("drawings list: deleted row does not resurrect on reseed", () => {
    // Delete removed id 29 from DB and file; shadow reset
    // reseeds the file from the DB snapshot (id 28 only).
    const db = [{ id: 28, aPrice: 47442.56 }];
    const reseededFile = [{ id: 28, aPrice: 47442.56 }];
    const { rows, fileOnly } = mergeDurableRows(reseededFile, db);
    expect(rows.map((r) => r.id)).toEqual([28]);
    expect(fileOnly).toEqual([]);
  });

  test("drawings list: created row survives shadow vanishing", () => {
    // Create wrote through to DB (id 29); shadow file reset
    // to the pre-create seed (id 28 only).
    const db = [{ id: 28 }, { id: 29 }];
    const file = [{ id: 28 }];
    expect(mergeDurableRows(file, db).rows.map((r) => r.id)).toEqual([
      28, 29,
    ]);
  });
});

describe("known risk pinned for Epic 7 (today's behavior)", () => {
  test("stale file-only row resurrects via union backfill", () => {
    // Today: a drawing deleted from the DB whose stale file
    // copy still carries it comes back as fileOnly and is
    // backfilled. Epic 7.2-7.4 (DB allocates ids, files
    // become export-only) removes this path; the live switch
    // needs Tony's approval with before/after counts.
    const db = [{ id: 28, aPrice: 100 }];
    const staleFile = [
      { id: 28, aPrice: 100 },
      { id: 29, aPrice: 200 }, // deleted in DB, stale in file
    ];
    const { rows, fileOnly } = mergeDurableRows(staleFile, db);
    expect(rows.map((r) => r.id)).toEqual([28, 29]);
    expect(fileOnly.map((r) => r.id)).toEqual([29]);
  });
});
