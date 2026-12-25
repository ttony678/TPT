import { describe, expect, test } from "bun:test";
import {
  clampHighlight,
  isTextEntryTarget,
  moveHighlight,
  resolveTickerEnter,
  shouldStartTickerSearch,
  type TickerSearchContext,
  type TickerSearchKey,
} from "./tickersearch";

const key = (k: string, mods: Partial<TickerSearchKey> = {}): TickerSearchKey => ({
  key: k,
  ctrlKey: false,
  metaKey: false,
  altKey: false,
  ...mods,
});

const ctx = (over: Partial<TickerSearchContext> = {}): TickerSearchContext => ({
  isMobile: false,
  dialogOpen: false,
  drawing: false,
  targetIsTextEntry: false,
  ...over,
});

describe("shouldStartTickerSearch (T2)", () => {
  test("plain letter or number on desktop starts search", () => {
    expect(shouldStartTickerSearch(key("b"), ctx())).toBe(true);
    expect(shouldStartTickerSearch(key("B"), ctx())).toBe(true);
    expect(shouldStartTickerSearch(key("1"), ctx())).toBe(true);
  });

  test("modified and non-character keys keep their jobs", () => {
    expect(shouldStartTickerSearch(key("z", { ctrlKey: true }), ctx())).toBe(false);
    expect(shouldStartTickerSearch(key("b", { metaKey: true }), ctx())).toBe(false);
    expect(shouldStartTickerSearch(key("b", { altKey: true }), ctx())).toBe(false);
    expect(shouldStartTickerSearch(key("b", { isComposing: true }), ctx())).toBe(false);
    expect(shouldStartTickerSearch(key("ArrowDown"), ctx())).toBe(false);
    expect(shouldStartTickerSearch(key("Escape"), ctx())).toBe(false);
    expect(shouldStartTickerSearch(key(" "), ctx())).toBe(false);
    expect(shouldStartTickerSearch(key("Delete"), ctx())).toBe(false);
  });

  test("phone layout, dialogs, and drawing never start search", () => {
    expect(shouldStartTickerSearch(key("b"), ctx({ isMobile: true }))).toBe(false);
    expect(shouldStartTickerSearch(key("b"), ctx({ dialogOpen: true }))).toBe(false);
    expect(shouldStartTickerSearch(key("b"), ctx({ drawing: true }))).toBe(false);
    expect(shouldStartTickerSearch(key("b"), ctx({ targetIsTextEntry: true }))).toBe(false);
  });
});

describe("isTextEntryTarget (T2 checkbox guard)", () => {
  test("text fields consume typing", () => {
    expect(isTextEntryTarget({ tagName: "INPUT", type: "text" })).toBe(true);
    expect(isTextEntryTarget({ tagName: "INPUT", type: "number" })).toBe(true);
    expect(isTextEntryTarget({ tagName: "INPUT", type: "datetime-local" })).toBe(true);
    expect(isTextEntryTarget({ tagName: "TEXTAREA" })).toBe(true);
    expect(isTextEntryTarget({ tagName: "SELECT" })).toBe(true);
    expect(isTextEntryTarget({ tagName: "DIV", isContentEditable: true })).toBe(true);
  });

  test("checkboxes and buttons do not block typing search", () => {
    expect(isTextEntryTarget({ tagName: "INPUT", type: "checkbox" })).toBe(false);
    expect(isTextEntryTarget({ tagName: "INPUT", type: "radio" })).toBe(false);
    expect(isTextEntryTarget({ tagName: "BUTTON" })).toBe(false);
    expect(isTextEntryTarget({ tagName: "BODY" })).toBe(false);
    expect(isTextEntryTarget(null)).toBe(false);
    expect(isTextEntryTarget(undefined)).toBe(false);
  });
});

describe("highlight movement (T3)", () => {
  test("moves one row and stops at the ends", () => {
    expect(moveHighlight(0, 1, 5)).toBe(1);
    expect(moveHighlight(4, 1, 5)).toBe(4);
    expect(moveHighlight(0, -1, 5)).toBe(0);
    expect(moveHighlight(2, -1, 5)).toBe(1);
    expect(moveHighlight(0, 1, 0)).toBe(0);
  });

  test("clamps a highlight left over from a longer list", () => {
    expect(clampHighlight(9, 3)).toBe(2);
    expect(clampHighlight(-1, 3)).toBe(0);
    expect(clampHighlight(0, 0)).toBe(0);
  });
});

describe("resolveTickerEnter (T1)", () => {
  const favorites = [
    { symbol: "BTCUSDT" },
    { symbol: "ETHUSDT" },
    { symbol: "LTCUSDT" },
    { symbol: "XRPUSDT" },
    { symbol: "MES1!" },
  ];

  test("fast Enter waits instead of loading the stale first row", () => {
    // Typed "ltc", Favorites (BTC first) still on screen.
    expect(
      resolveTickerEnter({
        typed: "ltc",
        resultsFor: "",
        placeholder: false,
        catalogFallback: false,
        results: favorites,
        highlight: 0,
      }),
    ).toEqual({ action: "wait" });
    // Debounce fired, previous results shown as placeholder.
    expect(
      resolveTickerEnter({
        typed: "ltc",
        resultsFor: "ltc",
        placeholder: true,
        catalogFallback: false,
        results: favorites,
        highlight: 0,
      }),
    ).toEqual({ action: "wait" });
  });

  test("results for the typed text load the highlighted row", () => {
    const results = [{ symbol: "LTCUSDT" }, { symbol: "LTCUSDC" }];
    expect(
      resolveTickerEnter({
        typed: "ltc",
        resultsFor: "ltc",
        placeholder: false,
        catalogFallback: false,
        results,
        highlight: 0,
      }),
    ).toEqual({ action: "choose", symbol: "LTCUSDT" });
    expect(
      resolveTickerEnter({
        typed: "ltc",
        resultsFor: "ltc",
        placeholder: false,
        catalogFallback: false,
        results,
        highlight: 1,
      }),
    ).toEqual({ action: "choose", symbol: "LTCUSDC" });
    // Highlight past the end of a shorter fresh list clamps.
    expect(
      resolveTickerEnter({
        typed: "ltc",
        resultsFor: "ltc",
        placeholder: false,
        catalogFallback: false,
        results,
        highlight: 9,
      }),
    ).toEqual({ action: "choose", symbol: "LTCUSDC" });
  });

  test("nonsense chooses nothing, chart stays", () => {
    expect(
      resolveTickerEnter({
        typed: "zzzzqq",
        resultsFor: "zzzzqq",
        placeholder: false,
        catalogFallback: false,
        results: [],
        highlight: 0,
      }),
    ).toEqual({ action: "none" });
  });

  test("empty query Enter loads the highlighted Favorite", () => {
    expect(
      resolveTickerEnter({
        typed: "",
        resultsFor: "",
        placeholder: false,
        catalogFallback: true,
        results: favorites,
        highlight: 2,
      }),
    ).toEqual({ action: "choose", symbol: "LTCUSDT" });
  });

  test("catalog down: typed text only picks a Favorite it names", () => {
    const base = {
      resultsFor: "ltc",
      placeholder: false,
      catalogFallback: true,
      results: favorites,
      highlight: 0,
    };
    expect(resolveTickerEnter({ ...base, typed: "ltc" })).toEqual({
      action: "choose",
      symbol: "LTCUSDT",
    });
    expect(resolveTickerEnter({ ...base, typed: "b", resultsFor: "b" })).toEqual({
      action: "choose",
      symbol: "BTCUSDT",
    });
    expect(
      resolveTickerEnter({ ...base, typed: "pepe", resultsFor: "pepe" }),
    ).toEqual({ action: "none" });
  });
});
