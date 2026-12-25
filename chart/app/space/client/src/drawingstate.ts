// Saving drawings and undo/redo (Epic 6.6, moved out of App.tsx
// unchanged): the create/update/delete/clear saves with their
// cache refresh and temp id -> server id handling, the undo and
// redo stacks, and applying one op per press. Pure stack/op
// shaping stays in undo.ts, the server merge in drawmerge.ts.
// App.tsx keeps the chart store, drawing aim, delete-selected /
// remove-all, the keyboard shortcuts and the buttons, and calls
// what this hook returns.
import {
  useRef,
  useState,
  type Dispatch,
  type RefObject,
  type SetStateAction,
} from "react";
import { useMutation, type QueryClient } from "@tanstack/react-query";
import { api, type ApiResponse } from "./api";
import type { DrawKind } from "./drawaim";
import {
  adjustSelectedIdx,
  dropDrawingOps,
  exactDrawingIndex,
  findInstanceIndex,
  lastDrawingIndexById,
  popOp,
  pushOp,
  remapStackIds,
  removeDrawingAt,
  removeOneDrawing,
  resolveTempIdentity,
  restoreFailedOp,
  type UndoOp,
} from "./undo";

type Setup = ApiResponse<typeof api, "listSetups">["setups"][number];

export interface Anchor {
  idx: number;
  price: number;
  time: number;
}
export interface LocalDrawing {
  id: number; // negative = unsaved temp
  type: "h" | "t";
  a: Anchor;
  b?: Anchor;
}

// The chart store fields this hook touches, and no others.
export interface DrawingStore {
  // Read and changed.
  drawings: LocalDrawing[];
  setups: Setup[];
  dirtyDrawings: Map<number, string>;
  selectedId: number | null;
  selectedIdx: number | null;
  candidateIdx: number | null;
  // candidateId only: a drawn exit ray's temp id -> server id.
  exitPick: { candidateId: number | null } | null;
  // Read only: undo/redo do nothing while aiming or picking.
  readonly drawAim: object | null;
  readonly pricePick: object | null;
}

export interface ExitPickState {
  kind: "existing" | "draw_t" | "draw_h";
  candidateId: number | null;
  priorExit: string;
  priorLine: string;
  setupId: number;
}

// Call once per App render with that render's values: symbol and
// the functions are read by closure, as they were inside App.
export function useDrawingState({
  S,
  symbol,
  queryClient,
  debugLog,
  draw,
  remapIdx,
  selectDrawingIndex,
  startDrawAim,
  exitPickRef,
  setExitPick,
  setSuExitLine,
  setMenu,
  setNotice,
}: {
  S: DrawingStore;
  symbol: string;
  queryClient: QueryClient;
  debugLog: (event: string, detail?: string) => void;
  draw: () => void;
  remapIdx: (d: LocalDrawing) => void;
  selectDrawingIndex: (di: number | null) => void;
  // Re-arms the tool when a drawn exit ray fails to save.
  startDrawAim: (kind: DrawKind) => void;
  exitPickRef: RefObject<ExitPickState | null>;
  setExitPick: Dispatch<SetStateAction<ExitPickState | null>>;
  setSuExitLine: Dispatch<SetStateAction<string>>;
  setMenu: (menu: null) => void;
  setNotice: (notice: string) => void;
}) {
  // Drawn candidate cancelled before its save returned: delete
  // the server row when the create lands so it cannot reappear.
  const cancelledTempRef = useRef<Set<number>>(new Set());
  const [drawingCount, setDrawingCount] = useState(0);
  // Drawing undo/redo (undo.ts): op stacks per symbol, counts
  // mirror for the tool buttons. Busy guards async recreates.
  const undoStackRef = useRef<UndoOp<LocalDrawing, Setup>[]>([]);
  const redoStackRef = useRef<UndoOp<LocalDrawing, Setup>[]>([]);
  const undoBusyRef = useRef(false);
  const [undoCount, setUndoCount] = useState(0);
  const [redoCount, setRedoCount] = useState(0);

  const invalidateDrawings = () =>
    queryClient.invalidateQueries({ queryKey: ["drawings", symbol] });

  const createMut = useMutation({
    mutationFn: (d: LocalDrawing) =>
      api.createDrawing({
        symbol,
        type: d.type,
        a: { time: d.a.time, price: d.a.price },
        b: d.b ? { time: d.b.time, price: d.b.price } : null,
      }),
    onSuccess: ({ drawing }, d) => {
      // Capture the temp id first: d is the same object as the
      // local drawing, so assigning local.id rewrites d.id too
      // and every temp-id comparison after it would miss.
      const tempId = d.id;
      // The create op was recorded at draw time under tempId;
      // save success only resolves its identity to the server
      // id, in place, so undo order stays draw order even
      // when saves land out of order (Dec 21 two-ray bug).
      const resolved = resolveTempIdentity(
        undoStackRef.current,
        redoStackRef.current,
        tempId,
        drawing.id,
      );
      undoStackRef.current = resolved.undoStack;
      redoStackRef.current = resolved.redoStack;
      if (cancelledTempRef.current.delete(tempId)) {
        // Cancelled while saving: remove the server row too.
        S.drawings = removeOneDrawing(S.drawings, tempId);
        deleteMut.mutate(drawing.id);
        syncCount();
        draw();
        return;
      }
      const local = S.drawings.find((x) => x.id === tempId);
      if (local) local.id = drawing.id;
      // Anchor dragged while the save was in flight: the
      // server row carries the drawn anchors, local carries
      // the moved ones (move op already recorded under the
      // temp id, remapped above). Persist the move now or a
      // reload silently un-moves the ray.
      if (
        local &&
        (local.a.time !== drawing.aTime ||
          local.a.price !== drawing.aPrice ||
          (local.b?.time ?? null) !== drawing.bTime ||
          (local.b?.price ?? null) !== drawing.bPrice)
      )
        updateMut.mutate({ ...local });
      // Dirty until a listDrawings row confirms it, so a
      // stale cached snapshot cannot drop the new drawing
      // on the next chart refetch (drawmerge.ts).
      S.dirtyDrawings.set(drawing.id, symbol);
      if (S.selectedId === tempId) S.selectedId = drawing.id;
      // Drawn exit candidate / confirmed exit ray: temp id
      // becomes the server id wherever it was recorded.
      if (S.exitPick?.candidateId === tempId) S.exitPick.candidateId = drawing.id;
      setExitPick((prev) =>
        prev && prev.candidateId === tempId
          ? { ...prev, candidateId: drawing.id }
          : prev,
      );
      setSuExitLine((prev) => (prev === String(tempId) ? String(drawing.id) : prev));
      syncCount();
      invalidateDrawings();
      draw();
    },
    onError: (e, d) => {
      // Save failed: the ray is gone, its draw-time create op
      // (and any in-flight anchor move) leaves the undo stack
      // so undo cannot target a ghost.
      undoStackRef.current = dropDrawingOps(undoStackRef.current, d.id);
      syncUndoCounts();
      S.drawings = removeOneDrawing(S.drawings, d.id);
      if (S.selectedId === d.id) selectDrawingIndex(null);
      const pick = exitPickRef.current;
      if (pick && pick.candidateId === d.id) {
        // Drawn exit ray failed to save: clear candidate and
        // re-arm the tool so it can be redrawn in place.
        if (S.exitPick) S.exitPick.candidateId = null;
        setExitPick({ ...pick, candidateId: null });
        startDrawAim(pick.kind === "draw_t" ? "t" : "h");
      }
      setSuExitLine((prev) => (prev === String(d.id) ? "" : prev));
      syncCount();
      setNotice(`Couldn't save drawing. ${e instanceof Error ? e.message : ""}`);
      draw();
    },
  });
  const updateMut = useMutation({
    mutationFn: (d: LocalDrawing) =>
      api.updateDrawing({
        id: d.id,
        a: { time: d.a.time, price: d.a.price },
        b: d.b ? { time: d.b.time, price: d.b.price } : null,
      }),
    // Dirty from drag end until a server row confirms the
    // new anchors: enabling Trends refetches the chart and
    // re-merges drawings, and a stale cached snapshot must
    // not undo the edit (drawmerge.ts, Tony Dec 21 2026).
    onMutate: (d) => {
      S.dirtyDrawings.set(d.id, symbol);
    },
    // Drag end: refetch so a drawing pushed by Muse/another
    // client mid-drag (merge skipped while S.drag) lands now.
    onSuccess: invalidateDrawings,
    onError: (e, d) => {
      // Save failed: server truth wins again, revert is
      // honest and the notice says why.
      S.dirtyDrawings.delete(d.id);
      setNotice(`Couldn't save moved anchor. ${e instanceof Error ? e.message : ""}`);
      invalidateDrawings();
    },
  });
  const deleteMut = useMutation({
    mutationFn: (id: number) => api.deleteDrawing({ id }),
    // A deleted drawing must not resurrect via the dirty
    // guard when its server row disappears.
    onMutate: (id) => {
      S.dirtyDrawings.delete(id);
    },
    onSuccess: invalidateDrawings,
    onError: (e) => {
      setNotice(`Couldn't delete drawing. ${e instanceof Error ? e.message : ""}`);
      invalidateDrawings();
    },
  });
  const clearMut = useMutation({
    mutationFn: () => api.clearDrawings({ symbol }),
    onMutate: () => {
      for (const [id, sym] of S.dirtyDrawings)
        if (sym === symbol) S.dirtyDrawings.delete(id);
    },
    onSuccess: invalidateDrawings,
    onError: (e) => {
      setNotice(`Couldn't remove drawings. ${e instanceof Error ? e.message : ""}`);
      invalidateDrawings();
    },
  });

  function syncCount() {
    setDrawingCount(S.drawings.length);
  }

  // ---- drawing undo/redo (undo.ts) ----
  // Ops record at draw (temp id, resolved to server id on
  // save), delete, clear, and anchor/ray move end, always in
  // the order Tony acted. Undo/redo apply against the
  // same server actions; recreating a ray assigns a new id
  // and both stacks remap. Restored setups keep createdAt
  // so expiry does not extend.
  function cloneDrawing(d: LocalDrawing): LocalDrawing {
    return { id: d.id, type: d.type, a: { ...d.a }, b: d.b ? { ...d.b } : undefined };
  }
  function syncUndoCounts() {
    setUndoCount(undoStackRef.current.length);
    setRedoCount(redoStackRef.current.length);
  }
  function recordUndo(op: UndoOp<LocalDrawing, Setup>) {
    undoStackRef.current = pushOp(undoStackRef.current, op);
    redoStackRef.current = [];
    syncUndoCounts();
  }
  function clearUndoStacks() {
    undoStackRef.current = [];
    redoStackRef.current = [];
    syncUndoCounts();
  }
  // Awaited by undo/redo: the busy guard and the drawings
  // invalidate in undoDrawings' finally must not run before
  // the server delete lands, or a refetch resurrects the ray
  // and a repeat/rapid press pops the next op meanwhile.
  async function deleteDrawingLocal(id: number, snap?: LocalDrawing) {
    // Unsaved ray undone/deleted before its save lands: mark
    // the temp cancelled so createMut deletes the server row
    // on success instead of resurrecting the ray. With a
    // snapshot, remove that instance, not an id twin.
    if (id < 0) cancelledTempRef.current.add(id);
    const idx = snap ? findInstanceIndex(S.drawings, snap) : -1;
    S.drawings =
      idx >= 0 ? removeDrawingAt(S.drawings, idx) : removeOneDrawing(S.drawings, id);
    S.setups = S.setups
      .filter((x) => x.drawingId !== id)
      .map((x) => (x.exitDrawingId === id ? { ...x, exitDrawingId: null } : x));
    // Keep selection on the same instance across the shift;
    // clearing only when the selected ray itself went away.
    if (idx >= 0) {
      const adj = adjustSelectedIdx(S.selectedIdx, idx);
      if (adj === null) selectDrawingIndex(null);
      else S.selectedIdx = adj;
      const adjCand = adjustSelectedIdx(S.candidateIdx, idx);
      S.candidateIdx = adjCand;
    } else if (S.selectedId === id) selectDrawingIndex(null);
    setMenu(null);
    syncCount();
    draw();
    if (id > 0) await deleteMut.mutateAsync(id);
  }
  async function recreateDrawing(
    snap: LocalDrawing,
  ): Promise<LocalDrawing> {
    const { drawing } = await api.createDrawing({
      symbol,
      type: snap.type,
      a: { time: snap.a.time, price: snap.a.price },
      b: snap.b ? { time: snap.b.time, price: snap.b.price } : null,
    });
    const local: LocalDrawing = { ...cloneDrawing(snap), id: drawing.id };
    remapIdx(local);
    S.drawings = [...S.drawings, local];
    S.dirtyDrawings.set(drawing.id, symbol);
    const map = new Map([[snap.id, drawing.id]]);
    undoStackRef.current = remapStackIds(undoStackRef.current, map);
    redoStackRef.current = remapStackIds(redoStackRef.current, map);
    syncCount();
    return local;
  }
  async function restoreSetup(
    su: Setup,
    drawingId: number,
    exitDrawingId: number | null,
  ) {
    const { id: _id, symbol: _sym, status: _st, ...rest } = su;
    const { setup } = await api.saveSetup({
      symbol,
      ...rest,
      drawingId,
      exitDrawingId,
    });
    const i = S.setups.findIndex((x) => x.drawingId === setup.drawingId);
    if (i >= 0) S.setups[i] = setup;
    else S.setups.push(setup);
  }
  async function restoreDeleted(
    op: Extract<UndoOp<LocalDrawing, Setup>, { kind: "delete" }>,
  ) {
    const local = await recreateDrawing(op.drawing);
    if (op.setup) {
      const exitId =
        op.setup.exitDrawingId !== null &&
        S.drawings.some((d) => d.id === op.setup?.exitDrawingId)
          ? op.setup.exitDrawingId
          : null;
      await restoreSetup(op.setup, local.id, exitId);
    }
    for (const ref of op.exitRefs) {
      const cur = S.setups.find((x) => x.drawingId === ref.drawingId);
      if (cur) await restoreSetup(cur, cur.drawingId, local.id);
    }
    selectDrawingIndex(S.drawings.indexOf(local));
  }
  function captureDeleteOp(
    id: number,
    idx?: number,
  ): Extract<UndoOp<LocalDrawing, Setup>, { kind: "delete" }> | null {
    const d = idx !== undefined && S.drawings[idx]?.id === id ? S.drawings[idx] : S.drawings[lastDrawingIndexById(S.drawings, id)];
    if (!d) return null;
    return {
      kind: "delete",
      drawing: cloneDrawing(d),
      setup: S.setups.find((x) => x.drawingId === id) ?? null,
      exitRefs: S.setups.filter(
        (x) => x.exitDrawingId === id && x.drawingId !== id,
      ),
    };
  }
  async function applyUndoOp(
    op: UndoOp<LocalDrawing, Setup>,
    dir: "undo" | "redo",
  ): Promise<UndoOp<LocalDrawing, Setup>> {
    switch (op.kind) {
      case "create":
        if (dir === "undo") {
          await deleteDrawingLocal(op.drawing.id, op.drawing);
          return op;
        }
        {
          const local = await recreateDrawing(op.drawing);
          selectDrawingIndex(S.drawings.indexOf(local));
          return { kind: "create", drawing: cloneDrawing(local) };
        }
      case "delete":
        if (dir === "undo") {
          await restoreDeleted(op);
          // Stacks remapped during recreate; return the op
          // with the live id for the redo stack.
          const live = S.drawings[S.drawings.length - 1];
          return live ? { ...op, drawing: cloneDrawing(live) } : op;
        }
        {
          const fresh =
            captureDeleteOp(
              op.drawing.id,
              findInstanceIndex(S.drawings, op.drawing),
            ) ?? op;
          await deleteDrawingLocal(op.drawing.id, op.drawing);
          return fresh;
        }
      case "clear":
        if (dir === "undo") {
          const map = new Map<number, number>();
          for (const snap of op.drawings) {
            const local = await recreateDrawing(snap);
            map.set(snap.id, local.id);
          }
          for (const su of op.setups) {
            const drawingId = map.get(su.drawingId);
            if (drawingId === undefined) continue;
            const exitId =
              su.exitDrawingId !== null
                ? (map.get(su.exitDrawingId) ??
                  (S.drawings.some((d) => d.id === su.exitDrawingId)
                    ? su.exitDrawingId
                    : null))
                : null;
            await restoreSetup(su, drawingId, exitId);
          }
          if (op.selectedIdx !== null && op.selectedIdx !== undefined && S.drawings.length) selectDrawingIndex(Math.min(op.selectedIdx, S.drawings.length - 1));
          return {
            kind: "clear",
            drawings: op.drawings.map((d) => ({
              ...d,
              id: map.get(d.id) ?? d.id,
            })),
            setups: op.setups,
            selectedIdx: op.selectedIdx ?? null,
          };
        }
        {
          const fresh: UndoOp<LocalDrawing, Setup> = {
            kind: "clear",
            drawings: S.drawings.map(cloneDrawing),
            setups: [...S.setups],
            selectedIdx: S.selectedIdx,
          };
          for (const d of S.drawings)
            if (d.id < 0) cancelledTempRef.current.add(d.id);
          S.drawings = [];
          S.setups = [];
          selectDrawingIndex(null);
          setMenu(null);
          syncCount();
          draw();
          await clearMut.mutateAsync();
          return fresh;
        }
      case "move": {
        // Instance-exact: LIFO means the ray still sits at
        // `after` (undo) / `before` (redo); match those
        // anchors (branch snapshot when recorded, else the
        // op anchors) so a duplicate-id twin never moves.
        const cur = dir === "undo" ? op.after : op.before;
        const idx = op.drawing
          ? exactDrawingIndex(S.drawings, { ...op.drawing, ...cur })
          : findInstanceIndex(S.drawings, {
              id: op.id,
              type: cur.b ? "t" : "h",
              a: cur.a,
              b: cur.b,
            });
        const d = idx >= 0 ? S.drawings[idx] : undefined;
        if (d) {
          const target = dir === "undo" ? op.before : op.after;
          d.a = { ...target.a };
          d.b = target.b ? { ...target.b } : undefined;
          remapIdx(d);
          selectDrawingIndex(S.drawings.indexOf(d));
          if (d.id > 0) await updateMut.mutateAsync({ ...d });
          draw();
        }
        return op;
      }
    }
  }
  async function undoDrawings() {
    if (undoBusyRef.current || S.drawAim || S.exitPick || S.pricePick) return;
    const popped = popOp(undoStackRef.current);
    if (!popped) return;
    const op = popped.op;
    undoBusyRef.current = true;
    undoStackRef.current = popped.rest;
    syncUndoCounts();
    debugLog("undo", `kind=${op.kind}`);
    try {
      const applied = await applyUndoOp(op, "undo");
      redoStackRef.current = pushOp(redoStackRef.current, applied);
    } catch (e) {
      undoStackRef.current = restoreFailedOp(undoStackRef.current, op);
      setNotice(`Couldn't undo. ${e instanceof Error ? e.message : ""}`);
    } finally {
      undoBusyRef.current = false;
      syncUndoCounts();
      invalidateDrawings();
      queryClient.invalidateQueries({ queryKey: ["setups", symbol] });
      syncCount();
      draw();
    }
  }
  async function redoDrawings() {
    if (undoBusyRef.current || S.drawAim || S.exitPick || S.pricePick) return;
    const popped = popOp(redoStackRef.current);
    if (!popped) return;
    const op = popped.op;
    undoBusyRef.current = true;
    redoStackRef.current = popped.rest;
    syncUndoCounts();
    debugLog("redo", `kind=${op.kind}`);
    try {
      const applied = await applyUndoOp(op, "redo");
      undoStackRef.current = pushOp(undoStackRef.current, applied);
    } catch (e) {
      redoStackRef.current = restoreFailedOp(redoStackRef.current, op);
      setNotice(`Couldn't redo. ${e instanceof Error ? e.message : ""}`);
    } finally {
      undoBusyRef.current = false;
      syncUndoCounts();
      invalidateDrawings();
      queryClient.invalidateQueries({ queryKey: ["setups", symbol] });
      syncCount();
      draw();
    }
  }

  return {
    drawingCount,
    undoCount,
    redoCount,
    undoStackRef,
    cancelledTempRef,
    createMut,
    updateMut,
    deleteMut,
    clearMut,
    syncCount,
    syncUndoCounts,
    cloneDrawing,
    recordUndo,
    clearUndoStacks,
    captureDeleteOp,
    undoDrawings,
    redoDrawings,
  };
}
