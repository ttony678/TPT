// Drawing popup placement (Tony Dec 26 2026): the selected
// drawing's menu must never block either anchor. Pure geometry
// so the flip/clamp choices are unit-tested without a chart.

export interface MenuPoint {
  x: number;
  y: number;
}

export interface MenuBounds {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface MenuSize {
  width: number;
  height: number;
}

// Anchor dot plus breathing room: an anchor this close to the
// menu edge still reads as blocked.
export const MENU_ANCHOR_CLEARANCE = 16;
export const MENU_EDGE_MARGIN = 8;

function clamp(value: number, lo: number, hi: number): number {
  return Math.min(Math.max(value, lo), Math.max(lo, hi));
}

// How many anchors the menu rect (expanded by clearance) covers.
function blockedAnchors(
  x: number,
  y: number,
  size: MenuSize,
  anchors: MenuPoint[],
  clearance: number,
): number {
  let blocked = 0;
  for (const a of anchors) {
    if (
      a.x > x - clearance &&
      a.x < x + size.width + clearance &&
      a.y > y - clearance &&
      a.y < y + size.height + clearance
    ) {
      blocked++;
    }
  }
  return blocked;
}

// Closest spot to `preferred` inside `bounds` that covers no
// anchor. Candidates sit on the boundaries of each anchor's
// forbidden zone (plus preferred and the clamped edges), which
// is where the closest feasible spot always lies for point
// obstacles. If no spot inside the bounds can clear every
// anchor (tiny pane, anchors spread wide), the spot covering
// the fewest anchors, then closest to preferred, wins.
export function placeMenuAvoidingAnchors(
  preferred: MenuPoint,
  size: MenuSize,
  bounds: MenuBounds,
  anchors: MenuPoint[],
  clearance: number = MENU_ANCHOR_CLEARANCE,
  margin: number = MENU_EDGE_MARGIN,
): MenuPoint {
  const minX = bounds.left + margin;
  const maxX = bounds.right - margin - size.width;
  const minY = bounds.top + margin;
  const maxY = bounds.bottom - margin - size.height;

  const xs = new Set<number>([preferred.x, minX, maxX]);
  const ys = new Set<number>([preferred.y, minY, maxY]);
  for (const a of anchors) {
    xs.add(a.x + clearance);
    xs.add(a.x - size.width - clearance);
    ys.add(a.y + clearance);
    ys.add(a.y - size.height - clearance);
  }

  let best: MenuPoint | null = null;
  let bestBlocked = Infinity;
  let bestDist = Infinity;
  for (const rawX of xs) {
    const x = clamp(rawX, minX, maxX);
    for (const rawY of ys) {
      const y = clamp(rawY, minY, maxY);
      const blocked = blockedAnchors(x, y, size, anchors, clearance);
      const dist = Math.hypot(x - preferred.x, y - preferred.y);
      if (
        blocked < bestBlocked ||
        (blocked === bestBlocked && dist < bestDist)
      ) {
        best = { x, y };
        bestBlocked = blocked;
        bestDist = dist;
      }
    }
  }
  // xs/ys are never empty, so best is always set.
  return best as MenuPoint;
}
