// Pull-to-refresh kill (Tony Dec 19 2026: disable it completely).
// The debug log showed iOS taking over a vertical cursor glide as
// page scroll / pull-to-refresh: pointercancel, then only raw
// touchmove + window-scroll, cursor frozen. CSS locks the document
// (theme.css: overflow hidden + overscroll-behavior none on the
// roots and every descendant), and App.tsx preventDefaults every
// touchmove that no inner scroller can actually consume, so the
// gesture can never chain out to the host's pull-to-refresh. The
// only scrollers that may still move are the ones with somewhere
// to go: setup pane + debug log (vertical), mobile bottom bar
// (horizontal). At their edges the move is blocked too.
// Pure decision here, unit-tested in pullrefresh.test.ts.

export interface ScrollBox {
  overflowX: string;
  overflowY: string;
  scrollLeft: number;
  scrollTop: number;
  scrollWidth: number;
  scrollHeight: number;
  clientWidth: number;
  clientHeight: number;
}

const EPS = 0.5;

function scrollable(overflow: string): boolean {
  return overflow === "auto" || overflow === "scroll";
}

// dx/dy are the finger's cumulative travel from touchstart.
// Finger down (dy > 0) scrolls content toward its top, so a box
// can consume it only while scrollTop > 0; finger up needs room
// below. Same shape horizontally. Dominant axis decides, so a
// vertical pull starting on the horizontal bottom bar is blocked
// even though the bar can scroll sideways.
export function touchMoveCanScroll(
  boxes: ScrollBox[],
  dx: number,
  dy: number,
): boolean {
  if (Math.abs(dy) >= Math.abs(dx)) {
    if (dy === 0) return false;
    return boxes.some((b) => {
      if (!scrollable(b.overflowY)) return false;
      const max = b.scrollHeight - b.clientHeight;
      if (max <= EPS) return false;
      return dy > 0 ? b.scrollTop > EPS : b.scrollTop < max - EPS;
    });
  }
  return boxes.some((b) => {
    if (!scrollable(b.overflowX)) return false;
    const max = b.scrollWidth - b.clientWidth;
    if (max <= EPS) return false;
    return dx > 0 ? b.scrollLeft > EPS : b.scrollLeft < max - EPS;
  });
}
