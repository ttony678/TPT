// Server drawings -> local merge (Tony Dec 21 2026 video:
// re-anchored his ETH hand trend, enabled Trends, and the
// line reverted to its old anchors when the trends dataset
// landed). The merge effect reruns on every chart payload
// change, and the drawings query cache can still hold the
// pre-edit snapshot then (structural sharing keeps the stale
// reference, so nothing re-merged at drag end). A drawing
// Tony just edited or created is therefore dirty until a
// server row confirms its exact anchors: a stale row, or a
// row not yet visible, never undoes the local edit. Clean
// drawings follow the server (cross-device edits, deletes).
// Pure so the merge unit-tests like raydrag.ts; App.tsx owns
// the dirty set and clears it on save error / delete.

export interface MergeAnchor {
  price: number;
  time: number;
}

export interface MergeDrawing {
  id: number; // negative = unsaved temp
  type: "h" | "t";
  a: MergeAnchor;
  b?: MergeAnchor;
}

export interface ServerDrawingRow {
  id: number;
  type: "h" | "t";
  aTime: number;
  aPrice: number;
  bTime: number | null;
  bPrice: number | null;
}

function rowMatchesLocal(row: ServerDrawingRow, local: MergeDrawing): boolean {
  if (row.type !== local.type) return false;
  if (row.aTime !== local.a.time || row.aPrice !== local.a.price) return false;
  if (row.bTime === null || row.bPrice === null) return local.b === undefined;
  return (
    local.b !== undefined &&
    row.bTime === local.b.time &&
    row.bPrice === local.b.price
  );
}

// Merge server rows into the local list. Dirty locals win
// over stale/missing rows and stay dirty; a dirty local the
// server now confirms is reported in `confirmed` so the
// caller can clear it. Unsaved temps (negative id) always
// survive. Result order: server order first, then surviving
// dirty-missing and temp locals in local order.
export function mergeServerDrawings<
  L extends MergeDrawing,
  R extends ServerDrawingRow,
>(
  local: L[],
  rows: R[],
  dirty: ReadonlySet<number>,
  fromRow: (row: R) => L,
): { drawings: L[]; confirmed: number[] } {
  const localById = new Map(local.map((d) => [d.id, d]));
  const confirmed: number[] = [];
  const seen = new Set<number>();
  const drawings: L[] = [];
  for (const row of rows) {
    seen.add(row.id);
    const mine = localById.get(row.id);
    if (mine && dirty.has(row.id)) {
      if (rowMatchesLocal(row, mine)) confirmed.push(row.id);
      drawings.push(mine);
    } else {
      drawings.push(fromRow(row));
    }
  }
  for (const d of local) {
    if (seen.has(d.id)) continue;
    if (d.id < 0 || dirty.has(d.id)) drawings.push(d);
  }
  return { drawings, confirmed };
}
