import { expect, test } from 'bun:test';
import { edgesOf, nextLine, snapMove, toGrid } from './snap.js';

const H = 609.6; // sheet height: y grid lines sit at H - k * spacing (whole mm from the bottom edge)

test('grid lines count from the bottom-left corner', () => {
  expect(toGrid(12.4, 5)).toBe(10);
  expect(toGrid(H - 12.6, 5, H)).toBeCloseTo(H - 15);
  expect(nextLine(10, 1, 5)).toBe(15); // on a line: the next one
  expect(nextLine(11, 1, 5)).toBe(15); // off the grid: the first line that way
  expect(nextLine(11, -1, 5)).toBe(10);
  expect(nextLine(10, 1, 5, 0, 5)).toBe(35); // Shift: five lines
});

test('a drag snaps its anchor to the grid', () => {
  const r = snapMove({ anchor: [100, 200], box: { l: 100, r: 110, t: 197, b: 200 }, d: [3.2, -1.1], edges: null, spacing: 5, grid: true, tol: 1, height: H });
  expect(100 + r.d[0]).toBe(105);
  expect(H - (200 + r.d[1])).toBeCloseTo(410); // 409.6 + 1.1 from the bottom -> 410
  expect(r.guides).toEqual({});
});

test("lining up with another label's edge wins over the grid, per axis", () => {
  const edges = edgesOf([{ l: 140, r: 150, t: 300, b: 303 }]);
  const r = snapMove({ anchor: [100, 200], box: { l: 100, r: 110, t: 197, b: 200 }, d: [39.6, 3], edges, spacing: 5, grid: true, tol: 1, height: H });
  expect(100 + r.d[0]).toBe(140); // left edges line up
  expect(r.guides.x).toBe(140);
  expect(r.guides.y).toBeUndefined(); // y: nothing near, so the grid
  expect(H - (200 + r.d[1])).toBeCloseTo(405);
});

test('snapping off leaves the move as it was', () => {
  const r = snapMove({ anchor: [100, 200], box: { l: 100, r: 110, t: 197, b: 200 }, d: [3.2, -1.1], edges: null, spacing: 5, grid: false, tol: 1, height: H });
  expect(r.d).toEqual([3.2, -1.1]);
});
