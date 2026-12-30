import { expect, test } from 'bun:test';
import { exportTables, filterRows, reviewRows, toCsv, tolText } from './sheetReview.js';

const header = ['Type', 'View', 'Axis / ID', 'Feature', 'Count', 'Nominal (mm or °)', 'Upper tol', 'Lower tol', 'Steel stock', 'Note', 'Printed text', 'Sheet X (mm)', 'Sheet Y (mm)'];
const read = (source) => ({
  source,
  sheets: [
    { name: 'Read from', header: ['Item', 'Value'], rows: [['Method', source]] },
    { name: 'Dimensions', header, rows: [
      ['Callout', 'TOP', 'H1', 'Hole Ø', 2, 4, 0.01, 0, '', 'THRU', '2×Ø4.000', 10, 20],
      ['Ordinate', 'FRONT', 'X', 'Length', 1, 15.87, null, null, 'YES', '', '15.870', 30, 40],
    ] },
  ],
});

test('tagged rows start confirmed, guessed ones need review', () => {
  expect(reviewRows(read('tags')).map((r) => r.status)).toEqual(['confirmed', 'confirmed']);
  const rows = reviewRows(read('text'));
  expect(rows[0]).toMatchObject({ id: 1, view: 'TOP', feature: 'Hole Ø', nominal: 4, qty: 2, note: 'H1 · THRU', status: 'review', x: 10 });
  expect([tolText(rows[0]), tolText(rows[1])]).toEqual(['+0.01 / 0', '—']);
});

test('search and status filter, export keeps only the reviewed rows', () => {
  const rows = reviewRows(read('tags'));
  rows[1].status = 'review';
  expect(filterRows(rows, 'thru', 'all').map((r) => r.id)).toEqual([1]);
  expect(filterRows(rows, '', 'review').map((r) => r.id)).toEqual([2]);
  const out = exportTables(read('tags'), [rows[0]]);
  expect(out.map((s) => s.name)).toEqual(['Read from', 'Dimensions']);
  expect(out[1].rows).toHaveLength(1);
  expect(toCsv([{ ...rows[0], note: 'a, "b"' }]).split('\r\n')[1]).toContain('"a, ""b"""');
});

test('CSV opens right in Excel: BOM, formula-like text kept as text, numbers untouched', () => {
  const csv = toCsv([{ ...reviewRows(read('tags'))[0], nominal: '-3.2', text: '-3.200 (INT)', note: '=HYPERLINK("x")' }]);
  expect(csv.startsWith('﻿#,')).toBe(true);
  const line = csv.split('\r\n')[1];
  expect(line).toContain(",-3.2,");
  expect(line).toContain(",'-3.200 (INT),");
  expect(line).toContain(`"'=HYPERLINK(""x"")"`);
});
