// Grid & snap for moving labels on the sheet. All values are SVG units = sheet mm, with y down from the top edge
// (the SVG's own frame). The grid is laid out from the sheet's bottom-left corner, like the DXF: x lines at
// multiples of the spacing, y lines at H - k * spacing. No DOM here, so it is tested on its own.

export const SPACINGS = [1, 2, 5, 10, 25]; // mm
export const DEFAULT_GRID = { show: true, snap: true, spacing: 5 };

/** Nearest grid line to v; origin = where a line is (0 for x, the sheet height for y). */
export const toGrid = (v, spacing, origin = 0) => Math.round((v - origin) / spacing) * spacing + origin;

/** The next grid line from v in direction dir (+1 / -1), `steps` lines on; v off the grid goes to the first line. */
export function nextLine(v, dir, spacing, origin = 0, steps = 1) {
  const g = (v - origin) / spacing;
  const k = dir > 0 ? Math.floor(g + 1e-6) + steps : Math.ceil(g - 1e-6) - steps;
  return k * spacing + origin;
}

// Edges a box offers to snap to: left, centre, right (xs) and top, middle, bottom (ys).
const xsOf = (b) => [b.l, (b.l + b.r) / 2, b.r];
const ysOf = (b) => [b.t, (b.t + b.b) / 2, b.b];

/** Lines (x and y lists) of the boxes of other labels, for edge snapping. */
export const edgesOf = (boxes) => ({ xs: boxes.flatMap(xsOf), ys: boxes.flatMap(ysOf) });

function nearest(cands, targets, tol) {
  let best = null;
  for (const c of cands) for (const t of targets) {
    const d = t - c;
    if (Math.abs(d) <= tol && (!best || Math.abs(d) < Math.abs(best.d))) best = { d, at: t };
  }
  return best;
}

/**
 * Snap a drag: the label's anchor (its value text's x, y), its box, and the raw move d = [dx, dy].
 * Each axis on its own: an edge or centre of the box lined up with another label's (within tol) wins; else, with
 * `grid`, the anchor goes to the nearest grid line. Returns { d, guides: { x?, y? } } (guides = lined-up edges).
 */
export function snapMove({ anchor, box, d, edges, spacing, grid, tol, height }) {
  const out = [...d];
  const guides = {};
  const moved = { l: box.l + d[0], r: box.r + d[0], t: box.t + d[1], b: box.b + d[1] };
  const ex = edges && nearest(xsOf(moved), edges.xs, tol);
  const ey = edges && nearest(ysOf(moved), edges.ys, tol);
  if (ex) {
    out[0] += ex.d;
    guides.x = ex.at;
  } else if (grid) out[0] = toGrid(anchor[0] + d[0], spacing) - anchor[0];
  if (ey) {
    out[1] += ey.d;
    guides.y = ey.at;
  } else if (grid) out[1] = toGrid(anchor[1] + d[1], spacing, height) - anchor[1];
  return { d: out, guides };
}
