import { expect, test } from 'bun:test';
import { layoutKey, sameLayout, textEdits } from './layout.js';

const L = (n) => ({ texts: {}, moves: n ? { 3: { was: '40.0', dx: n, dy: 0 } } : {} });

test('a moved label keeps its text', () => {
  expect(textEdits(L(2))).toEqual([{ i: 3, was: '40.0', text: null, dx: 2, dy: 0 }]);
});

test('an unchanged layout is not a change', () => {
  expect(sameLayout(L(2), L(2))).toBe(true);
  expect(sameLayout(L(2), L(3))).toBe(false);
});

test('measuring keeps the edits of the sheet', () => {
  expect(layoutKey('h', 0, { mode: 'CT', custom_dims: [{ a: [0, 0, 0], b: [1, 0, 0] }] })).toBe(layoutKey('h', 0, { mode: 'CT', custom_dims: [] }));
  expect(layoutKey('h', 0, { mode: 'CT', custom_dims: [] })).not.toBe(layoutKey('h', 0, { mode: 'NCT', custom_dims: [] }));
});
