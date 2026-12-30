// Drawing to Excel review: the Dimensions table from POST /api/sheet-read as rows to confirm, delete or add,
// and back to tables for the export. Pure functions, so they are tested without a browser.

const col = (header, name) => header.indexOf(name);

/** Review rows from the read sheets. A tagged sheet (source "tags") labels every value exactly, so its rows start
 *  confirmed; values found from page layout or plain text start as needing review. */
export function reviewRows(read) {
  const dims = read.sheets.find((s) => s.name === 'Dimensions');
  if (!dims) return [];
  const h = dims.header;
  const at = (r, name) => r[col(h, name)];
  const exact = read.source === 'tags';
  return dims.rows.map((r, i) => ({
    id: i + 1,
    view: at(r, 'View') || '',
    kind: at(r, 'Type') || '',
    feature: at(r, 'Feature') || '',
    nominal: at(r, 'Nominal (mm or °)'),
    upper: at(r, 'Upper tol'),
    lower: at(r, 'Lower tol'),
    qty: at(r, 'Count') ?? 1,
    note: [at(r, 'Axis / ID'), at(r, 'Note'), at(r, 'Steel stock') ? 'Steel stock' : ''].filter(Boolean).join(' · '),
    text: at(r, 'Printed text') || '',
    x: at(r, 'Sheet X (mm)'),
    y: at(r, 'Sheet Y (mm)'),
    conf: exact ? 'Exact' : read.source === 'layout' ? 'Layout' : 'Text',
    status: exact ? 'confirmed' : 'review',
  }));
}

const fmt = (v) => (v == null || v === '' ? '' : typeof v === 'number' ? (v > 0 ? `+${v}` : `${v}`) : String(v));
export const tolText = (r) => (r.upper == null && r.lower == null ? '—' : `${fmt(r.upper) || '0'} / ${fmt(r.lower) || '0'}`);

/** Rows matching the search text (number, view, type, nominal, note or printed text) and the status filter. */
export function filterRows(rows, query, status) {
  const q = query.trim().toLowerCase();
  return rows.filter(
    (r) =>
      (status === 'all' || r.status === status) &&
      (!q || [r.id, r.view, r.kind, r.feature, r.nominal, r.note, r.text].join(' ').toLowerCase().includes(q)),
  );
}

export const STATUS_LABEL = { confirmed: 'Confirmed', review: 'Needs review', missed: 'Missed' };
const HEADER = ['#', 'View', 'Type', 'Feature', 'Nominal', 'Upper tol', 'Lower tol', 'Qty', 'GD&T / Notes', 'Printed text', 'Confidence', 'Status', 'Sheet X (mm)', 'Sheet Y (mm)'];
const cells = (r) => [r.id, r.view, r.kind, r.feature, r.nominal ?? '', r.upper ?? '', r.lower ?? '', r.qty, r.note, r.text, r.conf, STATUS_LABEL[r.status], r.x ?? '', r.y ?? ''];

/** The workbook to export: the read sheets with Dimensions replaced by the reviewed rows (deleted rows left out). */
export function exportTables(read, rows) {
  const dims = { name: 'Dimensions', header: HEADER, rows: rows.map(cells) };
  const sheets = read.sheets.map((s) => (s.name === 'Dimensions' ? dims : s));
  return sheets.some((s) => s.name === 'Dimensions') ? sheets : [sheets[0], dims, ...sheets.slice(1)];
}

/** The reviewed Dimensions as CSV (RFC 4180 quoting) for Excel: a UTF-8 BOM so Ø ° ± read right, and a text
 *  that starts like a formula (=, +, -, @) but is no number gets a leading ' so Excel shows it, never runs it. */
export function toCsv(rows) {
  const safe = (v) => (typeof v === 'string' && /^[=+\-@\t\r]/.test(v) && !Number.isFinite(Number(v)) ? `'${v}` : String(v));
  const q = (v) => (/[",\r\n]/.test(safe(v)) ? `"${safe(v).replace(/"/g, '""')}"` : safe(v));
  return '﻿' + [HEADER, ...rows.map(cells)].map((r) => r.map(q).join(',')).join('\r\n');
}
