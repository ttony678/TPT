import { describe, expect, test } from "bun:test";
import {
  dropCreateOp,
  pushOp,
  remapStackIds,
  UNDO_CAP,
  type UndoOp,
} from "./undo";

interface D {
  id: number;
  type: "h" | "t";
}
interface S {
  drawingId: number;
  exitDrawingId: number | null;
}
type Op = UndoOp<D, S>;

const create = (id: number): Op => ({ kind: "create", drawing: { id, type: "h" } });

describe("pushOp", () => {
  test("appends and caps at UNDO_CAP, oldest dropped", () => {
    let stack: Op[] = [];
    for (let i = 1; i <= UNDO_CAP + 5; i++) stack = pushOp(stack, create(i));
    expect(stack.length).toBe(UNDO_CAP);
    expect(stack[0]).toEqual(create(6));
    expect(stack[stack.length - 1]).toEqual(create(UNDO_CAP + 5));
  });
});

describe("dropCreateOp", () => {
  test("discarded exit candidate leaves the stack, others stay", () => {
    const stack: Op[] = [
      create(1),
      create(2),
      { kind: "move", id: 2, before: { a: { idx: 0, price: 1, time: 0 } }, after: { a: { idx: 0, price: 2, time: 0 } } },
    ];
    const out = dropCreateOp(stack, 2);
    expect(out.length).toBe(2);
    expect(out[0]).toEqual(create(1));
    expect(out[1]?.kind).toBe("move");
  });
});

describe("remapStackIds", () => {
  test("recreated ray id remaps across every op kind", () => {
    const stack: Op[] = [
      create(7),
      {
        kind: "delete",
        drawing: { id: 7, type: "t" },
        setup: { drawingId: 7, exitDrawingId: 9 },
        exitRefs: [{ drawingId: 3, exitDrawingId: 7 }],
      },
      {
        kind: "clear",
        drawings: [{ id: 7, type: "h" }, { id: 8, type: "h" }],
        setups: [{ drawingId: 8, exitDrawingId: 7 }],
      },
      {
        kind: "move",
        id: 7,
        before: { a: { idx: 0, price: 1, time: 0 } },
        after: { a: { idx: 0, price: 2, time: 0 } },
      },
    ];
    const out = remapStackIds(stack, new Map([[7, 42]]));
    expect(out[0]).toEqual(create(42));
    const del = out[1];
    if (del?.kind !== "delete") throw new Error("delete op");
    expect(del.drawing.id).toBe(42);
    expect(del.setup).toEqual({ drawingId: 42, exitDrawingId: 9 });
    expect(del.exitRefs).toEqual([{ drawingId: 3, exitDrawingId: 42 }]);
    const clear = out[2];
    if (clear?.kind !== "clear") throw new Error("clear op");
    expect(clear.drawings.map((d) => d.id)).toEqual([42, 8]);
    expect(clear.setups).toEqual([{ drawingId: 8, exitDrawingId: 42 }]);
    const move = out[3];
    if (move?.kind !== "move") throw new Error("move op");
    expect(move.id).toBe(42);
    // Originals untouched
    expect(stack[0]).toEqual(create(7));
  });

  test("unknown ids pass through unchanged", () => {
    const stack: Op[] = [create(1)];
    expect(remapStackIds(stack, new Map([[9, 10]]))).toEqual(stack);
  });
});
