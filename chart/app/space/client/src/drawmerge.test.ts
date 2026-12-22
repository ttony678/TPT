import { describe, expect, test } from "bun:test";
import {
mergeServerDrawings,
type MergeDrawing,
type ServerDrawingRow,
} from "./drawmerge";

// Tony Dec 21 2026 ETH video: hand trend re-anchored
// Dec 4 1627.05 -> Dec 13 1497.07 (steep) to
// Dec 1 1722.46 -> Dec 8 1593 (shallow), then enabling
// Trends reverted it to the steep anchors.
const steep: ServerDrawingRow = {
  id: 3,
  type: "t",
  aTime: 1796342400,
  aPrice: 1627.05,
  bTime: 1797120000,
  bPrice: 1497.07,
};
const shallow: MergeDrawing = {
  id: 3,
  type: "t",
  a: { time: 1796083200, price: 1722.46 },
  b: { time: 1796688000, price: 1593 },
};
const fromRow = (row: ServerDrawingRow): MergeDrawing => ({
  id: row.id,
  type: row.type,
  a: { time: row.aTime, price: row.aPrice },
  b:
    row.bTime !== null && row.bPrice !== null
      ? { time: row.bTime, price: row.bPrice }
      : undefined,
});

describe("mergeServerDrawings", () => {
  test("stale server row never undoes a dirty hand edit", () => {
    const out = mergeServerDrawings([shallow], [steep], new Set([3]), fromRow);
    expect(out.drawings).toEqual([shallow]);
    expect(out.confirmed).toEqual([]);
  });

  test("server row confirming the edit clears dirty", () => {
    const row: ServerDrawingRow = {
      id: 3,
      type: "t",
      aTime: shallow.a.time,
      aPrice: shallow.a.price,
      bTime: shallow.b?.time ?? null,
      bPrice: shallow.b?.price ?? null,
    };
    const out = mergeServerDrawings([shallow], [row], new Set([3]), fromRow);
    expect(out.drawings).toEqual([shallow]);
    expect(out.confirmed).toEqual([3]);
  });

  test("dirty drawing missing from server rows survives", () => {
    const out = mergeServerDrawings([shallow], [], new Set([3]), fromRow);
    expect(out.drawings).toEqual([shallow]);
    expect(out.confirmed).toEqual([]);
  });

  test("clean drawing follows the server (cross-device edit)", () => {
    const out = mergeServerDrawings([shallow], [steep], new Set(), fromRow);
    expect(out.drawings).toEqual([fromRow(steep)]);
  });

  test("clean drawing deleted on the server is gone", () => {
    const out = mergeServerDrawings([shallow], [], new Set(), fromRow);
    expect(out.drawings).toEqual([]);
  });

  test("unsaved temp survives any merge", () => {
    const temp: MergeDrawing = {
      id: -1,
      type: "h",
      a: { time: 1794700800, price: 1845.19 },
    };
    const out = mergeServerDrawings([temp], [steep], new Set(), fromRow);
    expect(out.drawings).toEqual([fromRow(steep), temp]);
  });

  test("horizontal dirty edit is not confirmed by a trend row", () => {
    const local: MergeDrawing = {
      id: 25,
      type: "h",
      a: { time: 1794700800, price: 1900 },
    };
    const row: ServerDrawingRow = {
      id: 25,
      type: "h",
      aTime: 1794700800,
      aPrice: 1845.19,
      bTime: null,
      bPrice: null,
    };
    const out = mergeServerDrawings([local], [row], new Set([25]), fromRow);
    expect(out.drawings).toEqual([local]);
    expect(out.confirmed).toEqual([]);
  });
});
