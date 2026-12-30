import { expect, test } from 'bun:test';
import { NEW_FORM, describe, frameCells, fromForm, onSheet, show, toForm, toggle, upgrade, wire } from './gdt.js';

test('a two-frame composite goes from the form to the request and back', () => {
  const g = {
    kind: 'frame',
    rows: [
      { symbol: 'position', tol1: 'Ø.005(M)', tol2: '0.01(ST)', datums: ['C', 'A-B(M)', 'B'] },
      { symbol: 'position', tol1: 'Ø.001', tol2: '', datums: ['C'] },
    ],
    composite: true,
    below: '4X',
  };
  expect(fromForm(toForm(g))).toEqual(g);
  expect(describe(g)).toBe('Position Ø.005Ⓜ | 0.01⟨ST⟩ | C | A-BⓂ | B / Ø.001 | C — 4X');
});

test('the modifier buttons write what SolidWorks would', () => {
  expect(toggle('0.02', 'Ø')).toBe('Ø0.02');
  expect(toggle('Ø0.02', 'SØ')).toBe('SØ0.02');
  expect(toggle('SØ0.02', 'Ø')).toBe('Ø0.02');
  expect(toggle('Ø0.02', 'Ø')).toBe('0.02');
  expect(toggle('Ø0.02', 'M')).toBe('Ø0.02(M)');
  expect(toggle('Ø0.02(M)', 'P')).toBe('Ø0.02(M)(P)');
  expect(toggle('Ø0.02(M)(P)', 'M')).toBe('Ø0.02(P)');
  expect(toggle('A(M)', 'L', true)).toBe('A(L)'); // a datum keeps one modifier
  expect(toggle('A(L)', 'L', true)).toBe('A');
  expect(wire(show('SØ0.1(M)(ST)(U)'))).toBe('SØ0.1(M)(ST)(U)');
});

test('an incomplete form is not sent', () => {
  const row = (r) => ({ ...NEW_FORM, rows: [{ ...NEW_FORM.rows[0], ...r }, NEW_FORM.rows[1]] });
  expect(fromForm(row({ tol1: '' }))).toBeNull();
  expect(fromForm(row({ tol1: '1e9' }))).toBeNull();
  expect(fromForm(row({ datums: ['A(T)', '', ''] }))).toBeNull(); // a datum takes M, L or S
  expect(fromForm({ ...NEW_FORM, two: true })).toBeNull(); // the second frame needs its tolerance
  expect(fromForm({ ...NEW_FORM, kind: 'datum', letter: '' })).toBeNull();
  expect(fromForm(row({ datums: ['A', '', 'C'] })).rows[0].datums).toEqual(['A', 'C']); // empty datum cells are skipped
  expect(fromForm(row({ tol2: '0.1' })).rows[0].tol2).toBe(''); // Tolerance 2 off: not sent
});

test('a frame saved before rows is read as one row', () => {
  const old = { kind: 'frame', symbol: 'flatness', tol: '0.02', dia: true, mod: 'M', datums: ['A'], at: [1, 2] };
  expect(upgrade(old)).toEqual({ kind: 'frame', rows: [{ symbol: 'flatness', tol1: 'Ø0.02(M)', tol2: '', datums: ['A'] }], composite: false, below: '', at: [1, 2] });
});

test('the preview lays out cells like the server', () => {
  const [cells] = frameCells({ rows: [{ symbol: 'position', tol1: '0.1', tol2: '', datums: ['A', 'B'] }] });
  expect(cells.map((c) => c.kind)).toEqual(['symbol', 'tol', 'datum', 'datum']);
  expect(cells[0].w).toBe(6);
  expect(cells[2].x).toBeCloseTo(6 + 3 + 3 * (0.556 * 2 + 0.278), 5);
});

test('a placement stays on the sheet', () => {
  expect(onSheet([-5, 700])).toEqual([0, 609.6]);
  expect(onSheet([100.1234, 50])).toEqual([100.12, 50]);
});
