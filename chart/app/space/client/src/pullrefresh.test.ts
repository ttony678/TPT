// Synthetic pull-to-refresh sequences (Tony Dec 19 2026: disable
// it completely). A touchmove may scroll only when an inner
// scroller (setup pane, debug log, bottom bar) can consume the
// finger's dominant-axis travel; everything else is blocked so
// iOS never takes the gesture over as page scroll / refresh.
import { describe, expect, test } from "bun:test";
import { touchMoveCanScroll, type ScrollBox } from "./pullrefresh";

const pane = (scrollTop: number): ScrollBox => ({
  overflowX: "visible",
  overflowY: "auto",
  scrollLeft: 0,
  scrollTop,
  scrollWidth: 360,
  scrollHeight: 1200,
  clientWidth: 360,
  clientHeight: 600,
});

const bar = (scrollLeft: number): ScrollBox => ({
  overflowX: "auto",
  overflowY: "visible",
  scrollLeft,
  scrollTop: 0,
  scrollWidth: 900,
  scrollHeight: 52,
  clientWidth: 390,
  clientHeight: 52,
});

describe("touchMoveCanScroll", () => {
  test("chart / header / backdrop: no scroller, every pull blocked", () => {
    expect(touchMoveCanScroll([], 0, 80)).toBe(false);
    expect(touchMoveCanScroll([], 0, -80)).toBe(false);
    expect(touchMoveCanScroll([], 80, 0)).toBe(false);
  });

  test("pane at top: pull down blocked, push up scrolls", () => {
    expect(touchMoveCanScroll([pane(0)], 0, 80)).toBe(false);
    expect(touchMoveCanScroll([pane(0)], 0, -80)).toBe(true);
  });

  test("pane mid-scroll: both directions consume", () => {
    expect(touchMoveCanScroll([pane(300)], 0, 80)).toBe(true);
    expect(touchMoveCanScroll([pane(300)], 0, -80)).toBe(true);
  });

  test("pane at bottom: push up blocked, pull down scrolls", () => {
    expect(touchMoveCanScroll([pane(600)], 0, -80)).toBe(false);
    expect(touchMoveCanScroll([pane(600)], 0, 80)).toBe(true);
  });

  test("pane with nothing to scroll: blocked both ways", () => {
    const short = { ...pane(0), scrollHeight: 500 };
    expect(touchMoveCanScroll([short], 0, 80)).toBe(false);
    expect(touchMoveCanScroll([short], 0, -80)).toBe(false);
  });

  test("bottom bar: vertical pull blocked, horizontal swipe scrolls", () => {
    expect(touchMoveCanScroll([bar(0)], 4, 80)).toBe(false);
    expect(touchMoveCanScroll([bar(0)], -80, 4)).toBe(true);
    expect(touchMoveCanScroll([bar(0)], 80, 4)).toBe(false);
    expect(touchMoveCanScroll([bar(510)], -80, 4)).toBe(false);
    expect(touchMoveCanScroll([bar(510)], 80, 4)).toBe(true);
  });

  test("nested scrollers: outer pane consumes when inner is at edge", () => {
    const inner = { ...pane(0), scrollHeight: 700 };
    expect(touchMoveCanScroll([inner, pane(300)], 0, 80)).toBe(true);
    expect(touchMoveCanScroll([inner, pane(0)], 0, 80)).toBe(false);
  });

  test("no travel yet: blocked, nothing to scroll", () => {
    expect(touchMoveCanScroll([pane(300)], 0, 0)).toBe(false);
  });
});
