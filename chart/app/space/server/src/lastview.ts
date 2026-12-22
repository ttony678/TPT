// Last-view durability (Dec 21 2026 bug: Tony closed on
// BTC 1d and reopened on LTC 1d). saveLastView used to write
// only the privileged host's shadow prefs.json, which is not
// durable across invokes (same hazard as drawings): when the
// shadow file vanished, the next seed restored the stale
// Space DB row (LTC) over the BTC pick. The Space DB is the
// durable store, so a save writes it FIRST and the file store
// second; a read trusts the DB row and repairs a stale or
// reseeded file copy from it. File store stays the core-owned
// working copy + mirror export source. Generic rules for all
// chart state live in ./durable.ts (Tony Dec 21 2026).
import { getDurable, saveDurable } from "./durable";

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

export function saveDurableLastView<V extends LastView>(
  view: V,
  deps: {
    writeDb: (view: V) => Promise<unknown>;
    writeFile: (view: V) => Promise<unknown>;
  },
): Promise<V> {
  return saveDurable(view, deps);
}

export function getDurableLastView<V extends LastView>(deps: {
  readDb: () => Promise<V | null>;
  readFile: () => Promise<V>;
  repairFile: (view: V) => Promise<unknown>;
  fallback: V;
}): Promise<V> {
  return getDurable<V>({
    readDb: deps.readDb,
    readFile: deps.readFile,
    repairFile: deps.repairFile,
    equals: sameLastView,
    fallback: deps.fallback,
  });
}
