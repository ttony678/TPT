// Drawing undo/redo ops (Tony Dec 20 2026, drawing edit
// polish): every drawing mutation records its inverse -
// create, delete (with its setup and any setups using it as
// exit ray), clear-all, and anchor/ray move. App.tsx applies
// ops against the server actions; recreating a deleted ray
// assigns a NEW server id, so ops still on either stack that
// reference the old id remap to the new one (remapOpIds),
// otherwise undoing an older create would delete a ghost.
// Pure stack/op shaping only, unit-tested like drawaim.ts.
// One undo/redo press = exactly one op (Tony Dec 21 2026:
// undo seemed to remove ALL drawings). The create/move apply
// paths had no await, so the busy guard cleared in a
// microtask and held-key repeats (e.repeat unguarded, core
// too) each popped another op, walking the stack to empty.
// undoRedoAction ignores repeats, popOp takes one op, and
// removeOneDrawing removes one instance even if ids collide.
// Create ops record at DRAW time under a unique temp id, not
// on server-save success (Tony Dec 21 2026: drew two rays,
// undo removed the first). Recording on success made stack
// order save-completion order: undo before the newest ray's
// save landed (or saves landing out of order) popped the
// oldest ray. Save success only remaps temp id -> server id
// in place (resolveTempIdentity), preserving draw order.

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
  | { kind: "clear"; drawings: D[]; setups: S[]; selectedIdx?: number | null }
  | { kind: "move"; id: number; before: RayAnchors; after: RayAnchors; drawing?: D };

export const UNDO_CAP = 50;

export function pushOp<D extends UndoDrawingLike, S extends UndoSetupLike>(
  stack: UndoOp<D, S>[],
  op: UndoOp<D, S>,
): UndoOp<D, S>[] {
  const next = [...stack, op];
  return next.length > UNDO_CAP ? next.slice(next.length - UNDO_CAP) : next;
}

// Exactly one op per press: the newest, the rest untouched.
export function popOp<D extends UndoDrawingLike, S extends UndoSetupLike>(
  stack: UndoOp<D, S>[],
): { op: UndoOp<D, S>; rest: UndoOp<D, S>[] } | null {
  const op = stack[stack.length - 1];
  return op === undefined ? null : { op, rest: stack.slice(0, -1) };
}

// Unique temp identity per drawn ray: -now, forced strictly
// decreasing so two rays confirmed in the same millisecond
// never share an id (identity collision makes undo remove
// the first match, the oldest ray).
export function nextTempDrawingId(now: number, lastTempId: number): number {
  const candidate = -Math.max(1, Math.floor(now));
  return candidate < lastTempId ? candidate : lastTempId - 1;
}

// Remove exactly one drawing instance by id: the NEWEST
// match. A filter-by-id removes every duplicate too, and a
// first-match removal takes the oldest ray when ids collide;
// one undo must take only its own (newest) drawing.
export function removeOneDrawing<D extends UndoDrawingLike>(
  drawings: D[],
  id: number,
): D[] {
  for (let i = drawings.length - 1; i >= 0; i--) {
    if (drawings[i]?.id === id)
      return [...drawings.slice(0, i), ...drawings.slice(i + 1)];
  }
  return drawings;
}

// Fallback instance for an id-only state: the NEWEST match.
// Selection itself is index identity (core parity): with a
// duplicate id (horizontal + trend sharing one server id),
// clicking the OLDER trend resolved by id to the newest
// horizontal and painted its anchors (Tony Dec 21 2026).
// resolveDrawingIndex keeps the clicked instance; the id is
// only a validity check / fallback when no index is known.
export function exactDrawingIndex<D extends SelectionDrawingLike>(drawings:D[],snap:D):number{for(let i=drawings.length-1;i>=0;i--){const d=drawings[i]!;if(d.id===snap.id&&d.type===snap.type&&d.a.time===snap.a.time&&d.a.price===snap.a.price&&(d.b?.time??null)===(snap.b?.time??null)&&(d.b?.price??null)===(snap.b?.price??null))return i;}return lastDrawingIndexById(drawings,snap.id);}
export function restoreFailedOp<D extends UndoDrawingLike,S extends UndoSetupLike>(stack:UndoOp<D,S>[],op:UndoOp<D,S>):UndoOp<D,S>[]{return pushOp(stack,op);}
export function lastDrawingIndexById<D extends UndoDrawingLike>(
  drawings: D[],
  id: number | null,
): number {
  if (id === null) return -1;
  for (let i = drawings.length - 1; i >= 0; i--) {
    if (drawings[i]?.id === id) return i;
  }
  return -1;
}

export interface UndoKeyLike {
  key: string;
  ctrlKey: boolean;
  metaKey: boolean;
  shiftKey: boolean;
  repeat: boolean;
}

// Held-key auto-repeat is not a new press: repeats map to no
// action, so holding Ctrl+Z undoes one op, not the stack.
export function undoRedoAction(e: UndoKeyLike): "undo" | "redo" | null {
  if (e.repeat || !(e.ctrlKey || e.metaKey)) return null;
  const key = e.key.toLowerCase();
  if (key === "z") return e.shiftKey ? "redo" : "undo";
  if (key === "y") return "redo";
  return null;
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
        ...op,
        drawings: op.drawings.map(drawing),
        setups: op.setups.map((su) => remapSetup(su, map)),
      };
    case "move": {
      const id = map.get(op.id);
      return id === undefined ? op : { ...op, id, drawing: op.drawing ? drawing(op.drawing) : undefined };
    }
  }
}

export function remapStackIds<
  D extends UndoDrawingLike,
  S extends UndoSetupLike,
>(stack: UndoOp<D, S>[], map: Map<number, number>): UndoOp<D, S>[] {
  return stack.map((op) => remapOpIds(op, map));
}

// A drawn ray's save landed: its temp identity becomes the
// server id everywhere it was recorded, in place. Stack
// order is draw order and never changes here, so undo stays
// LIFO by when Tony drew, not by when saves resolved.
export function resolveTempIdentity<
  D extends UndoDrawingLike,
  S extends UndoSetupLike,
>(
  undoStack: UndoOp<D, S>[],
  redoStack: UndoOp<D, S>[],
  tempId: number,
  serverId: number,
): { undoStack: UndoOp<D, S>[]; redoStack: UndoOp<D, S>[] } {
  const map = new Map([[tempId, serverId]]);
  return {
    undoStack: remapStackIds(undoStack, map),
    redoStack: remapStackIds(redoStack, map),
  };
}

export interface SelectionDrawingLike extends UndoDrawingLike {
  type: string;
  a: { time: number; price: number };
  b?: { time: number; price: number };
}

export function resolveDrawingIndex<D extends UndoDrawingLike>(
  drawings: D[],
  id: number | null,
  idx: number | null,
): number {
  if (id === null) return -1;
  if (idx !== null && drawings[idx]?.id === id) return idx;
  return lastDrawingIndexById(drawings, id);
}

// Instance-exact lookup for an op snapshot (audit Dec 21
// 2026): delete/move apply resolved by id alone, first match
// for the snapshot and newest match for the removal, so with
// a duplicate id the undo could snapshot one ray and remove
// its twin. Exact id+type+anchors wins (newest such), id-only
// newest is the fallback when anchors already moved on.
export function findInstanceIndex<D extends SelectionDrawingLike>(
  drawings: D[],
  snap: SelectionDrawingLike,
): number {
  for (let i = drawings.length - 1; i >= 0; i--) {
    const d = drawings[i];
    if (
      d &&
      d.id === snap.id &&
      d.type === snap.type &&
      d.a.time === snap.a.time &&
      d.a.price === snap.a.price &&
      (d.b?.time ?? null) === (snap.b?.time ?? null) &&
      (d.b?.price ?? null) === (snap.b?.price ?? null)
    )
      return i;
  }
  return lastDrawingIndexById(drawings, snap.id);
}

// Remove the instance at idx (the selected one), never an
// id twin elsewhere in the list.
export function removeDrawingAt<D extends UndoDrawingLike>(
  drawings: D[],
  idx: number,
): D[] {
  return idx < 0 || idx >= drawings.length
    ? drawings
    : [...drawings.slice(0, idx), ...drawings.slice(idx + 1)];
}

// Removing an instance shifts every later index: keep the
// selection on the same ray (null when the selected ray
// itself was removed), or selectedIdx points at the next
// ray and its anchors light instead.
export function adjustSelectedIdx(
  selectedIdx: number | null,
  removedIdx: number,
): number | null {
  if (selectedIdx === null || removedIdx < 0) return selectedIdx;
  if (selectedIdx === removedIdx) return null;
  return selectedIdx > removedIdx ? selectedIdx - 1 : selectedIdx;
}

// A ray that never saved (create failed / exit candidate
// discarded) leaves no ops behind: its create AND any anchor
// move recorded while the save was in flight, or undo would
// target a ghost.
export function dropDrawingOps<
  D extends UndoDrawingLike,
  S extends UndoSetupLike,
>(stack: UndoOp<D, S>[], id: number): UndoOp<D, S>[] {
  return stack.filter(
    (op) =>
      !(op.kind === "create" && op.drawing.id === id) &&
      !(op.kind === "move" && op.id === id),
  );
}

// Server merge recreates drawing objects and can reorder
// (mapped rows, then unsaved temps): re-find the selected
// instance by id+type+anchors, occurrence-ranked among exact
// matches, never by id alone (duplicate-id h/t pair).
export function reselectDrawingIndex<D extends SelectionDrawingLike>(
  prev: D[],
  prevIdx: number | null,
  next: D[],
): number {
  if (prevIdx === null) return -1;
  const target = prev[prevIdx];
  if (!target) return -1;
  const same = (d: D) =>
    d.id === target.id &&
    d.type === target.type &&
    d.a.time === target.a.time &&
    d.a.price === target.a.price &&
    (d.b?.time ?? null) === (target.b?.time ?? null) &&
    (d.b?.price ?? null) === (target.b?.price ?? null);
  const rank = prev.slice(0, prevIdx).filter(same).length;
  const matches = next
    .map((d, i) => (same(d) ? i : -1))
    .filter((i) => i >= 0);
  return matches[Math.min(rank, matches.length - 1)] ?? -1;
}
