// Runs the real useDrawingState hook without React, a browser, or
// a network: react / react-query / api are stubbed, and each api
// call stays pending until the test settles it, so undo and redo
// can be pressed while a save is still in progress.
// Run: bun test client/src/drawingstate.test.ts
import { beforeEach, describe, expect, mock, test } from "bun:test";
import type { LocalDrawing } from "./drawingstate";

type Any = any;
interface Call {
  name: string;
  args: Any;
  resolve: (v?: Any) => void;
  reject: (e: Error) => void;
}
let calls: Call[] = [];
const api = new Proxy({} as Any, {
  get: (_t, name: string) => (args: Any) =>
    new Promise((resolve, reject) => {
      calls.push({ name, args, resolve, reject });
    }),
});
mock.module("./api", () => ({ api }));
mock.module("react", () => ({
  useRef: (current: Any) => ({ current }),
  useState: (init: Any) => [init, () => {}],
}));
// Same callback order as react-query: onMutate, call, then
// onSuccess/onError before the mutateAsync promise settles.
mock.module("@tanstack/react-query", () => ({
  useMutation: (o: Any) => {
    const mutateAsync = async (v: Any) => {
      o.onMutate?.(v);
      try {
        const out = await o.mutationFn(v);
        o.onSuccess?.(out, v);
        return out;
      } catch (e) {
        o.onError?.(e, v);
        throw e;
      }
    };
    return { mutateAsync, mutate: (v: Any) => void mutateAsync(v).catch(() => {}) };
  },
}));
const { useDrawingState } = await import("./drawingstate");

const flush = () => new Promise((r) => setTimeout(r, 0));
const ray = (id: number, price = 100): LocalDrawing => ({
  id,
  type: "h",
  a: { idx: 1, time: 1000, price },
});
const row = (d: LocalDrawing, id: number) => ({
  drawing: {
    id,
    type: d.type,
    aTime: d.a.time,
    aPrice: d.a.price,
    bTime: d.b?.time ?? null,
    bPrice: d.b?.price ?? null,
  },
});
const setupOn = (drawingId: number, exitDrawingId: number | null = null): Any => ({
  id: 1,
  symbol: "ETHUSDT",
  status: "pending",
  createdAt: 123,
  drawingId,
  exitDrawingId,
});

function rig(over: Any = {}) {
  const S: Any = {
    drawings: [],
    setups: [],
    dirtyDrawings: new Map(),
    selectedId: null,
    selectedIdx: null,
    candidateIdx: null,
    exitPick: null,
    drawAim: null,
    pricePick: null,
    ...over,
  };
  const invalidated: Any[] = [];
  const logs: string[] = [];
  const notices: string[] = [];
  const armed: string[] = [];
  const exitPickRef: Any = { current: null };
  let exitLine = "";
  const h = useDrawingState({
    S,
    symbol: "ETHUSDT",
    queryClient: {
      invalidateQueries: (q: Any) => void invalidated.push(q.queryKey),
    } as Any,
    debugLog: (event, detail) => void logs.push(`${event} ${detail}`),
    draw: () => {},
    remapIdx: () => {},
    selectDrawingIndex: (di) => {
      S.selectedIdx = di;
      S.selectedId = di === null ? null : (S.drawings[di]?.id ?? null);
    },
    startDrawAim: (kind) => void armed.push(kind),
    exitPickRef,
    setExitPick: (next: Any) => {
      exitPickRef.current =
        typeof next === "function" ? next(exitPickRef.current) : next;
    },
    setSuExitLine: (next: Any) => {
      exitLine = typeof next === "function" ? next(exitLine) : next;
    },
    setMenu: () => {},
    setNotice: (n) => void notices.push(n),
  });
  // What App's confirmAimAnchor does with a finished ray.
  const drawRay = (d: LocalDrawing) => {
    S.drawings.push(d);
    h.recordUndo({ kind: "create", drawing: h.cloneDrawing(d) });
    h.createMut.mutate(d);
  };
  return {
    S, h, invalidated, logs, notices, armed, exitPickRef, drawRay,
    ids: () => S.drawings.map((d: LocalDrawing) => d.id),
    exitLine: () => exitLine,
    setExitLine: (v: string) => { exitLine = v; },
  };
}
const last = () => calls[calls.length - 1]!;
const names = () => calls.map((c) => c.name);

beforeEach(() => {
  calls = [];
});

describe("create while saving", () => {
  test("save success swaps temp id for server id everywhere", async () => {
    const r = rig({ exitPick: { candidateId: -5 }, selectedId: -5, selectedIdx: 0 });
    r.exitPickRef.current = { kind: "draw_h", candidateId: -5 };
    r.setExitLine("-5");
    const d = ray(-5);
    r.drawRay(d);
    last().resolve(row(d, 41));
    await flush();
    expect(r.ids()).toEqual([41]);
    expect(r.S.selectedId).toBe(41);
    expect(r.S.exitPick.candidateId).toBe(41);
    expect(r.exitPickRef.current.candidateId).toBe(41);
    expect(r.exitLine()).toBe("41");
    expect((r.h.undoStackRef.current[0] as Any).drawing.id).toBe(41);
    expect(r.S.dirtyDrawings.get(41)).toBe("ETHUSDT");
    expect(r.invalidated).toEqual([["drawings", "ETHUSDT"]]);
    expect(names()).toEqual(["createDrawing"]);
  });

  test("anchor moved during the save is saved under the server id", async () => {
    const r = rig();
    const d = ray(-5, 100);
    r.drawRay(d);
    const drawn = row(d, 41);
    d.a.price = 120;
    last().resolve(drawn);
    await flush();
    expect(last().name).toBe("updateDrawing");
    expect(last().args).toMatchObject({ id: 41, a: { price: 120 } });
  });

  test("undo before the save lands deletes the server row", async () => {
    const r = rig();
    const d = ray(-5);
    r.drawRay(d);
    const create = last();
    await r.h.undoDrawings();
    expect(r.ids()).toEqual([]);
    expect(names()).toEqual(["createDrawing"]);
    create.resolve(row(d, 41));
    await flush();
    expect(r.ids()).toEqual([]);
    expect(last().name).toBe("deleteDrawing");
    expect(last().args).toEqual({ id: 41 });
    expect(r.h.cancelledTempRef.current.size).toBe(0);
    // Redo recreates it (the op outlived the temp id).
    const redo = r.h.redoDrawings();
    expect(last().name).toBe("createDrawing");
    last().resolve(row(ray(-5), 42));
    await redo;
    expect(r.ids()).toEqual([42]);
  });

  test("two rays: undo takes the newest while both saves are pending", async () => {
    const r = rig();
    r.drawRay(ray(-5, 100));
    r.drawRay(ray(-6, 110));
    await r.h.undoDrawings();
    expect(r.ids()).toEqual([-5]);
    expect(r.logs).toEqual(["undo kind=create"]);
  });

  test("failed save drops the ray and its ops, re-arms an exit ray", async () => {
    const r = rig({ exitPick: { candidateId: -5 } });
    r.exitPickRef.current = { kind: "draw_t", candidateId: -5 };
    r.drawRay(ray(-5));
    last().reject(new Error("offline"));
    await flush();
    expect(r.ids()).toEqual([]);
    expect(r.h.undoStackRef.current).toEqual([]);
    expect(r.S.exitPick.candidateId).toBeNull();
    expect(r.armed).toEqual(["t"]);
    expect(r.notices).toEqual(["Couldn't save drawing. offline"]);
  });
});

describe("undo / redo", () => {
  test("a second press waits for the first to finish", async () => {
    const r = rig({ drawings: [ray(1), ray(2, 110)] });
    for (const d of r.S.drawings)
      r.h.recordUndo({ kind: "create", drawing: r.h.cloneDrawing(d) });
    const first = r.h.undoDrawings();
    await r.h.undoDrawings();
    expect(r.ids()).toEqual([1]);
    expect(names()).toEqual(["deleteDrawing"]);
    expect(r.invalidated).toEqual([]);
    last().resolve();
    await first;
    expect(r.invalidated).toEqual([
      ["drawings", "ETHUSDT"],
      ["drawings", "ETHUSDT"],
      ["setups", "ETHUSDT"],
    ]);
    const second = r.h.undoDrawings();
    last().resolve();
    await second;
    expect(r.ids()).toEqual([]);
  });

  test("redo recreates under a new id and older ops follow it", async () => {
    const d = ray(1, 120);
    const r = rig({ drawings: [d] });
    r.h.recordUndo({
      kind: "move",
      id: 1,
      before: { a: { ...d.a, price: 100 } },
      after: { a: { ...d.a } },
      drawing: r.h.cloneDrawing(d),
    });
    r.h.recordUndo(r.h.captureDeleteOp(1, 0)!);
    r.S.drawings = [];
    const undoDelete = r.h.undoDrawings();
    last().resolve(row(d, 50));
    await undoDelete;
    expect(r.ids()).toEqual([50]);
    const undoMove = r.h.undoDrawings();
    expect(last().args).toMatchObject({ id: 50, a: { price: 100 } });
    last().resolve();
    await undoMove;
    expect(r.S.drawings[0].a.price).toBe(100);
    const redoMove = r.h.redoDrawings();
    last().resolve();
    await redoMove;
    expect(r.S.drawings[0].a.price).toBe(120);
    expect(r.logs).toEqual(["undo kind=delete", "undo kind=move", "redo kind=move"]);
  });

  test("undo delete restores its setup on the new ray id", async () => {
    const r = rig({ drawings: [ray(1)], setups: [setupOn(1)] });
    r.h.recordUndo(r.h.captureDeleteOp(1, 0)!);
    r.S.drawings = [];
    r.S.setups = [];
    const p = r.h.undoDrawings();
    last().resolve(row(ray(1), 50));
    await flush();
    expect(last().name).toBe("saveSetup");
    expect(last().args).toMatchObject({ drawingId: 50, createdAt: 123 });
    expect(last().args).not.toHaveProperty("status");
    last().resolve({ setup: setupOn(50) });
    await p;
    expect(r.S.setups.map((s: Any) => s.drawingId)).toEqual([50]);
  });

  test("undo clear remaps setups and exit rays; redo clears again", async () => {
    const r = rig({ drawings: [ray(1), ray(2, 110)], setups: [setupOn(1, 2)] });
    r.h.recordUndo({
      kind: "clear",
      drawings: r.S.drawings.map(r.h.cloneDrawing),
      setups: [...r.S.setups],
      selectedIdx: 1,
    });
    r.S.drawings = [];
    r.S.setups = [];
    const p = r.h.undoDrawings();
    last().resolve(row(ray(1), 51));
    await flush();
    last().resolve(row(ray(2, 110), 52));
    await flush();
    expect(last().args).toMatchObject({ drawingId: 51, exitDrawingId: 52 });
    last().resolve({ setup: setupOn(51, 52) });
    await p;
    expect(r.ids()).toEqual([51, 52]);
    expect(r.S.selectedIdx).toBe(1);
    const redo = r.h.redoDrawings();
    expect(r.ids()).toEqual([]);
    expect(last().name).toBe("clearDrawings");
    last().resolve();
    await redo;
    expect(r.h.undoStackRef.current.map((op) => op.kind)).toEqual(["clear"]);
  });

  test("a failed undo goes back on the stack and frees the guard", async () => {
    const r = rig({ drawings: [ray(1)] });
    r.h.recordUndo({ kind: "create", drawing: ray(1) });
    const p = r.h.undoDrawings();
    last().reject(new Error("offline"));
    await p;
    expect(r.h.undoStackRef.current.length).toBe(1);
    expect(r.notices).toEqual([
      "Couldn't delete drawing. offline",
      "Couldn't undo. offline",
    ]);
    const again = r.h.undoDrawings();
    expect(names()).toEqual(["deleteDrawing", "deleteDrawing"]);
    last().resolve();
    await again;
    expect(r.h.undoStackRef.current).toEqual([]);
  });

  test("ignored while aiming or picking", async () => {
    for (const busy of [
      { drawAim: {} },
      { exitPick: { candidateId: null } },
      { pricePick: {} },
    ]) {
      const r = rig({ drawings: [ray(1)], ...busy });
      r.h.recordUndo({ kind: "create", drawing: ray(1) });
      await r.h.undoDrawings();
      expect(r.ids()).toEqual([1]);
      expect(r.logs).toEqual([]);
    }
  });
});
