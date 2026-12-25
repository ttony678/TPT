// Durable chart state (Tony Dec 21 2026: "one truth, no
// shadow races"). The Space DB is the only truth for chart
// user state (drawings, setup copies, indicator prefs, last
// view); the privileged host's $TPT_HOME/chart files are a
// working copy + mirror/export source and are not durable
// across invokes (shadow tree: files vanish and reseed from
// the DB snapshot). Rules every state kind follows:
//   save: DB first (or ack only after the DB write lands
//         when core must allocate/derive first), file second;
//         a file failure never loses the save, the next read
//         repairs the file from the DB.
//   read: DB wins; a stale/reseeded file copy is repaired
//         from the DB, never the other way round. A file-only
//         legacy value (saved before write-through existed)
//         backfills the DB once, then DB is truth.
//   list: DB rows only (Epic 7.4 retired the union/backfill
//         repair; see ./storage.ts). A stale file cannot
//         resurrect a deleted row or overwrite another row.
// Favorites are not state: core FAVORITES is a constant list,
// nothing to persist until Tony can edit it.

export async function saveDurable<V>(
  value: V,
  deps: {
    writeDb: (value: V) => Promise<unknown>;
    writeFile: (value: V) => Promise<unknown>;
  },
): Promise<V> {
  // DB first: if it fails, nothing claims success. If the
  // shadow file write fails after the DB landed, the value
  // is still durable; the next read repairs the file.
  await deps.writeDb(value);
  try {
    await deps.writeFile(value);
  } catch {
    // Durable already; getDurable repairs the file.
  }
  return value;
}

export async function getDurable<V>(deps: {
  readDb: () => Promise<V | null>;
  readFile: () => Promise<V | null>;
  repairFile: (value: V) => Promise<unknown>;
  backfillDb?: (value: V) => Promise<unknown>;
  equals: (a: V, b: V) => boolean;
  fallback: V;
}): Promise<V> {
  let dbValue: V | null = null;
  try {
    dbValue = await deps.readDb();
  } catch {
    dbValue = null;
  }
  if (dbValue !== null) {
    try {
      const fileValue = await deps.readFile();
      if (fileValue === null || !deps.equals(fileValue, dbValue)) {
        await deps.repairFile(dbValue);
      }
    } catch {
      // DB value is the answer either way; a shadow file
      // that cannot be read or repaired must not win.
    }
    return dbValue;
  }
  try {
    const fileValue = await deps.readFile();
    if (fileValue !== null) {
      // Legacy file-only value: adopt it into the DB once so
      // every later read is DB-truth. Best effort: a failed
      // backfill still returns the value this once.
      try {
        await deps.backfillDb?.(fileValue);
      } catch {
        // Next read retries the backfill.
      }
      return fileValue;
    }
  } catch {
    // Fall through to fallback.
  }
  return deps.fallback;
}
