// Drawing undo/redo ops (Tony Dec 20 2026, drawing edit
// polish): every drawing mutation records its inverse -
// create, delete (with its setup and any setups using it as
// exit ray), clear-all, and anchor/ray move. App.tsx applies
// ops against the server actions; recreating a deleted ray
// assigns a NEW server id, so ops still on either stack that
// reference the old id remap to the new one (remapOpIds),
// otherwise undoing an older create would delete a ghost.
// Pure stack/op shaping only, unit-tested like drawaim.ts.

import type { RayAnchors } from "./raydrag";

export interface UndoDrawingLike {
  id: number;
}

export interface UndoSetupLike {
  drawingId: number;
  exitDrawingId: number | null;
}

export type UndoOp<D extends UndoDrawingLike, S extends UndoSetupLike> =
  | { kind: "create"; drawing: D }
  | { kind: "delete"; drawing: D; setup: S | null; exitRefs: S[] }
  | { kind: "clear"; drawings: D[]; setups: S[] }
  | { kind: "move"; id: number; before: RayAnchors; after: RayAnchors };

export const UNDO_CAP = 50;

export function pushOp<D extends UndoDrawingLike, S extends UndoSetupLike>(
  stack: UndoOp<D, S>[],
  op: UndoOp<D, S>,
): UndoOp<D, S>[] {
  const next = [...stack, op];
  return next.length > UNDO_CAP ? next.slice(next.length - UNDO_CAP) : next;
}

// A drawn exit candidate discarded on X was never a kept
// drawing: its create op leaves the stack so undo cannot
// resurrect a ray Tony threw away.
export function dropCreateOp<D extends UndoDrawingLike, S extends UndoSetupLike>(
  stack: UndoOp<D, S>[],
  id: number,
): UndoOp<D, S>[] {
  return stack.filter((op) => !(op.kind === "create" && op.drawing.id === id));
}

function remapSetup<S extends UndoSetupLike>(
  su: S,
  map: Map<number, number>,
): S {
  const drawingId = map.get(su.drawingId) ?? su.drawingId;
  const exitDrawingId =
    su.exitDrawingId !== null
      ? (map.get(su.exitDrawingId) ?? su.exitDrawingId)
      : null;
  return drawingId === su.drawingId && exitDrawingId === su.exitDrawingId
    ? su
    : { ...su, drawingId, exitDrawingId };
}

export function remapOpIds<D extends UndoDrawingLike, S extends UndoSetupLike>(
  op: UndoOp<D, S>,
  map: Map<number, number>,
): UndoOp<D, S> {
  const drawing = (d: D): D => {
    const id = map.get(d.id);
    return id === undefined ? d : { ...d, id };
  };
  switch (op.kind) {
    case "create":
      return { kind: "create", drawing: drawing(op.drawing) };
    case "delete":
      return {
        kind: "delete",
        drawing: drawing(op.drawing),
        setup: op.setup ? remapSetup(op.setup, map) : null,
        exitRefs: op.exitRefs.map((su) => remapSetup(su, map)),
      };
    case "clear":
      return {
        kind: "clear",
        drawings: op.drawings.map(drawing),
        setups: op.setups.map((su) => remapSetup(su, map)),
      };
    case "move": {
      const id = map.get(op.id);
      return id === undefined ? op : { ...op, id };
    }
  }
}

export function remapStackIds<
  D extends UndoDrawingLike,
  S extends UndoSetupLike,
>(stack: UndoOp<D, S>[], map: Map<number, number>): UndoOp<D, S>[] {
  return stack.map((op) => remapOpIds(op, map));
}
