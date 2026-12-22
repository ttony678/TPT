import { describe, expect, test } from "bun:test";
import {
  adjustSelectedIdx,
  dropCreateOp,
  dropDrawingOps,
  findInstanceIndex,
  exactDrawingIndex,
  removeDrawingAt,
  restoreFailedOp,
  lastDrawingIndexById,
  nextTempDrawingId,
  popOp,
  pushOp,
  remapStackIds,
  removeOneDrawing,
  reselectDrawingIndex,
  resolveDrawingIndex,
  resolveTempIdentity,
  undoRedoAction,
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

describe("one press = exactly one op (Dec 21 remove-all bug)", () => {
  const key = (over: Partial<Parameters<typeof undoRedoAction>[0]> = {}) => ({
    key: "z",
    ctrlKey: true,
    metaKey: false,
    shiftKey: false,
    repeat: false,
    ...over,
  });

  test("popOp takes only the newest op, rest untouched", () => {
    const stack: Op[] = [create(1), create(2), create(3)];
    const popped = popOp(stack);
    expect(popped?.op).toEqual(create(3));
    expect(popped?.rest).toEqual([create(1), create(2)]);
    expect(stack.length).toBe(3);
    expect(popOp([])).toBeNull();
  });

  test("held-key repeats are not presses", () => {
    expect(undoRedoAction(key())).toBe("undo");
    expect(undoRedoAction(key({ repeat: true }))).toBeNull();
    expect(undoRedoAction(key({ shiftKey: true }))).toBe("redo");
    expect(undoRedoAction(key({ shiftKey: true, repeat: true }))).toBeNull();
    expect(undoRedoAction(key({ key: "y" }))).toBe("redo");
    expect(undoRedoAction(key({ key: "y", repeat: true }))).toBeNull();
    expect(undoRedoAction(key({ ctrlKey: false, metaKey: true }))).toBe("undo");
    expect(undoRedoAction(key({ ctrlKey: false }))).toBeNull();
    expect(undoRedoAction(key({ key: "x" }))).toBeNull();
  });

  test("a repeat burst undoes one create, never all drawings", () => {
    // The bug shape: create-undo applied synchronously, so
    // every auto-repeat event popped the next create until
    // the chart was empty. Dispatch now goes through
    // undoRedoAction, so the burst yields one pop + one
    // removal and the other drawings survive.
    let stack: Op[] = [create(1), create(2), create(3)];
    let drawings: D[] = [
      { id: 1, type: "h" },
      { id: 2, type: "h" },
      { id: 3, type: "t" },
    ];
    const events = [key(), ...Array.from({ length: 20 }, () => key({ repeat: true }))];
    for (const e of events) {
      if (undoRedoAction(e) !== "undo") continue;
      const popped = popOp(stack);
      if (!popped || popped.op.kind !== "create") throw new Error("create op");
      stack = popped.rest;
      drawings = removeOneDrawing(drawings, popped.op.drawing.id);
    }
    expect(drawings.map((d) => d.id)).toEqual([1, 2]);
    expect(stack).toEqual([create(1), create(2)]);
  });

  test("removeOneDrawing takes the newest instance on duplicate ids", () => {
    const drawings: D[] = [
      { id: 1, type: "h" },
      { id: 2, type: "h" },
      { id: 2, type: "t" },
      { id: 3, type: "h" },
    ];
    // The trend ray is the newest id-2 instance; the older
    // horizontal ray with the same id must survive.
    expect(removeOneDrawing(drawings, 2)).toEqual([
      { id: 1, type: "h" },
      { id: 2, type: "h" },
      { id: 3, type: "h" },
    ]);
    expect(removeOneDrawing(drawings, 99)).toEqual(drawings);
    expect(drawings.length).toBe(4);
  });

  test("selection paints one instance on duplicate ids", () => {
    // Tony Dec 21 2026: clicking one drawing lit every
    // drawing's anchors. Id equality matches all duplicates;
    // the paint index must resolve to exactly one (newest,
    // the one hitDrawing's topmost click selects).
    const drawings: D[] = [
      { id: 2, type: "h" },
      { id: 3, type: "h" },
      { id: 2, type: "t" },
    ];
    expect(lastDrawingIndexById(drawings, 2)).toBe(2);
    expect(lastDrawingIndexById(drawings, 3)).toBe(1);
    expect(lastDrawingIndexById(drawings, 99)).toBe(-1);
    expect(lastDrawingIndexById(drawings, null)).toBe(-1);
  });

  test("click older duplicate trend paints trend, not horizontal", () => {
    // Exact repro Dec 21 2026: horizontal + trend share id 7,
    // horizontal newest. Click horizontal (idx 1) anchors ok;
    // click trend (idx 0) still showed horizontal anchors
    // because paint resolved id -> newest. Index identity:
    const drawings = [
      { id: 7, type: "t" as const, a: { time: 1, price: 10 }, b: { time: 2, price: 12 } },
      { id: 7, type: "h" as const, a: { time: 3, price: 11 } },
    ];
    expect(resolveDrawingIndex(drawings, 7, 1)).toBe(1);
    expect(resolveDrawingIndex(drawings, 7, 0)).toBe(0);
    expect(resolveDrawingIndex(drawings, 7, null)).toBe(1);
    // Server merge reorders (mapped rows then temps): the
    // selected trend is re-found by type+anchors at idx 1.
    const merged = [drawings[1]!, drawings[0]!];
    expect(reselectDrawingIndex(drawings, 0, merged)).toBe(1);
    expect(reselectDrawingIndex(drawings, 1, merged)).toBe(0);
  });
});

describe("two rays: undo removes newest, redo restores it (Dec 21)", () => {
  test("create ops record at draw time; saves resolve out of order", () => {
    // Tony drew ray A then ray B and pressed undo while B's
    // save was still in flight. Recording creates on save
    // success left only A on the stack, so undo removed A,
    // the oldest. Now both ops exist at draw time under
    // unique temp ids, newest on top.
    const tempA = nextTempDrawingId(1000, 0);
    const tempB = nextTempDrawingId(1000, tempA); // same ms
    expect(tempA).toBe(-1000);
    expect(tempB).toBe(-1001);
    expect(nextTempDrawingId(1005, tempB)).toBe(-1005);

    let undo: Op[] = [];
    let redo: Op[] = [];
    let drawings: D[] = [];
    for (const [id, type] of [
      [tempA, "h"],
      [tempB, "t"],
    ] as const) {
      drawings.push({ id, type });
      undo = pushOp(undo, { kind: "create", drawing: { id, type } });
    }

    // Undo before either save lands: newest ray B goes, A stays.
    const popped = popOp(undo);
    if (!popped || popped.op.kind !== "create") throw new Error("create op");
    expect(popped.op.drawing).toEqual({ id: tempB, type: "t" });
    undo = popped.rest;
    drawings = removeOneDrawing(drawings, popped.op.drawing.id);
    redo = pushOp(redo, popped.op);
    expect(drawings).toEqual([{ id: tempA, type: "h" }]);

    // Redo restores B (recreated under a fresh server id in
    // App; here the snapshot returns as drawn).
    const redoPopped = popOp(redo);
    if (!redoPopped || redoPopped.op.kind !== "create")
      throw new Error("create op");
    redo = redoPopped.rest;
    drawings.push({ ...redoPopped.op.drawing });
    undo = pushOp(undo, redoPopped.op);
    expect(drawings.map((d) => d.id)).toEqual([tempA, tempB]);

    // Saves land out of order, B first: identities remap in
    // place, stack order stays draw order A under B.
    ({ undoStack: undo, redoStack: redo } = resolveTempIdentity(
      undo,
      redo,
      tempB,
      202,
    ));
    ({ undoStack: undo, redoStack: redo } = resolveTempIdentity(
      undo,
      redo,
      tempA,
      101,
    ));
    expect(undo).toEqual([
      { kind: "create", drawing: { id: 101, type: "h" } },
      { kind: "create", drawing: { id: 202, type: "t" } },
    ]);

    // Undo now removes B's server identity, never A.
    drawings = drawings.map((d) => ({
      ...d,
      id: d.id === tempA ? 101 : 202,
    }));
    const again = popOp(undo);
    if (!again || again.op.kind !== "create") throw new Error("create op");
    expect(again.op.drawing.id).toBe(202);
    drawings = removeOneDrawing(drawings, again.op.drawing.id);
    expect(drawings).toEqual([{ id: 101, type: "h" }]);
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

describe("instance-exact delete/move (audit Dec 21)", () => {
  // Duplicate id 7: older trend, newer horizontal. Deleting
  // the selected trend must snapshot AND remove the trend;
  // id-only first/newest matching split that across twins.
  const drawings = [
    { id: 7, type: "t" as const, a: { time: 1, price: 10 }, b: { time: 2, price: 12 } },
    { id: 7, type: "h" as const, a: { time: 3, price: 11 } },
    { id: 9, type: "h" as const, a: { time: 4, price: 20 } },
  ];

  test("findInstanceIndex matches type+anchors, not just id", () => {
    expect(findInstanceIndex(drawings, drawings[0]!)).toBe(0);
    expect(findInstanceIndex(drawings, drawings[1]!)).toBe(1);
    // Anchors moved on (server merge): newest id match.
    expect(
      findInstanceIndex(drawings, { id: 7, type: "t", a: { time: 9, price: 99 }, b: { time: 10, price: 100 } }),
    ).toBe(1);
    expect(findInstanceIndex(drawings, { id: 42, type: "h", a: { time: 1, price: 1 } })).toBe(-1);
  });

  test("removeDrawingAt removes only the selected instance", () => {
    expect(removeDrawingAt(drawings, 0).map((d) => d.type)).toEqual(["h", "h"]);
    expect(removeDrawingAt(drawings, 1).map((d) => d.type)).toEqual(["t", "h"]);
    expect(removeDrawingAt(drawings, -1)).toEqual(drawings);
    expect(removeDrawingAt(drawings, 99)).toEqual(drawings);
  });

  test("move undo targets the moved anchor's ray, twin untouched", () => {
    // Trend anchor b moved 12 -> 13; undo snapshot is the
    // after-state. The horizontal twin keeps its anchors.
    const after = [
      { id: 7, type: "t" as const, a: { time: 1, price: 10 }, b: { time: 2, price: 13 } },
      drawings[1]!,
    ];
    const idx = findInstanceIndex(after, {
      id: 7,
      type: "t",
      a: { time: 1, price: 10 },
      b: { time: 2, price: 13 },
    });
    expect(idx).toBe(0);
  });

  test("adjustSelectedIdx keeps selection on the same ray", () => {
    expect(adjustSelectedIdx(2, 0)).toBe(1);
    expect(adjustSelectedIdx(0, 2)).toBe(0);
    expect(adjustSelectedIdx(1, 1)).toBeNull();
    expect(adjustSelectedIdx(null, 0)).toBeNull();
    expect(adjustSelectedIdx(2, -1)).toBe(2);
  });

  test("dropDrawingOps clears create+move of a never-saved ray", () => {
    const stack: Op[] = [
      create(1),
      create(-5),
      { kind: "move", id: -5, before: { a: { idx: 0, price: 1, time: 0 } }, after: { a: { idx: 0, price: 2, time: 0 } } },
      { kind: "move", id: 1, before: { a: { idx: 0, price: 1, time: 0 } }, after: { a: { idx: 0, price: 2, time: 0 } } },
    ];
    expect(dropDrawingOps(stack, -5)).toEqual([stack[0]!, stack[3]!]);
  });
});

describe("audit exact instance + failed op", () => {
  test("duplicate id exact snapshot and index removal", () => {
    const drawings = [
      { id: 7, type: "t" as const, a: { time: 1, price: 10 }, b: { time: 2, price: 12 } },
      { id: 7, type: "h" as const, a: { time: 3, price: 11 } },
    ];
    expect(exactDrawingIndex(drawings, drawings[0]!)).toBe(0);
    expect(removeDrawingAt(drawings, 0)).toEqual([drawings[1]!]);
  });
  test("failed undo/redo op returns to stack top", () => {
    expect(restoreFailedOp([create(1)], create(2))).toEqual([create(1), create(2)]);
  });
  test("clear op carries selected index through remap", () => {
    const op: Op = { kind: "clear", drawings: [{ id: 7, type: "h" }], setups: [], selectedIdx: 0 };
    expect(remapStackIds([op], new Map([[7, 8]]))[0]).toEqual({ kind: "clear", drawings: [{ id: 8, type: "h" }], setups: [], selectedIdx: 0 });
  });
});
