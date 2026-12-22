// Last-view durability (Dec 21 2026 bug: Tony closed on
// BTC 1d and reopened on LTC 1d). saveLastView used to write
// only the privileged host's shadow prefs.json, which is not
// durable across invokes (same hazard as drawings): when the
// shadow file vanished, the next seed restored the stale
// Space DB row (LTC) over the BTC pick. The Space DB is the
// durable store, so a save writes it FIRST and the file store
// second; a read trusts the DB row and repairs a stale or
// reseeded file copy from it. File store stays the core-owned
// working copy + mirror export source.

export interface LastView {
  symbol: string;
  tf: string;
}

export function sameLastView(
  a: LastView | null | undefined,
  b: LastView | null | undefined,
): boolean {
  return !!a && !!b && a.symbol === b.symbol && a.tf === b.tf;
}

export async function saveDurableLastView<V extends LastView>(
  view: V,
  deps: {
    writeDb: (view: V) => Promise<unknown>;
    writeFile: (view: V) => Promise<unknown>;
  },
): Promise<V> {
  // DB first: if it fails, nothing claims success and the
  // client notice fires. If the shadow file write fails after
  // the DB landed, the view is still durable; the next read
  // repairs the file from the DB row.
  await deps.writeDb(view);
  try {
    await deps.writeFile(view);
  } catch {
    // Durable already; getDurableLastView repairs the file.
  }
  return view;
}

export async function getDurableLastView<V extends LastView>(
  deps: {
    readDb: () => Promise<V | null>;
    readFile: () => Promise<V>;
    repairFile: (view: V) => Promise<unknown>;
    fallback: V;
  },
): Promise<V> {
  let dbView: V | null = null;
  try {
    dbView = await deps.readDb();
  } catch {
    dbView = null;
  }
  if (dbView) {
    try {
      const fileView = await deps.readFile();
      if (!sameLastView(fileView, dbView)) {
        await deps.repairFile(dbView);
      }
    } catch {
      // DB row is the answer either way; a shadow file that
      // cannot be read or repaired must not resurrect LTC.
    }
    return dbView;
  }
  try {
    return await deps.readFile();
  } catch {
    return deps.fallback;
  }
}
