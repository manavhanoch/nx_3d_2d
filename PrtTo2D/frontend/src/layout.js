// Hand changes to one sheet, kept apart so neither undoes the other:
//   texts: { i: { was, text } }   text edits from the Edit button
//   moves: { i: { was, dx, dy } } label positions from dragging (sheet mm, y up)
//   gdt:   [ app.Gdt ]             feature control frames and datum symbols placed by hand (gdt.js), drawn last
// i = the text's data-i in the SVG, was = the text the build drew there (the server skips an entry whose text differs).
// Saved in this browser per STEP file (content hash), part and view settings, so a reopened sheet comes back as left.
// shortcut: browser storage only (not shared between computers); move it to the server when sheets are shared.

import { upgrade } from './gdt.js';

export const EMPTY_LAYOUT = { texts: {}, moves: {}, gdt: [] };
const PREFIX = 'drawing-studio:layout:';

// Measured dimensions are no part of the key: the server numbers their texts last, so edits stay when one is added or removed.
export const layoutKey = (fileHash, comp, opts) => `${PREFIX}${fileHash}:${comp}:${JSON.stringify({ ...opts, custom_dims: [] })}`;

export function loadLayout(key) {
  try {
    const l = JSON.parse(localStorage.getItem(key));
    return l && l.texts && l.moves ? { ...l, gdt: Array.isArray(l.gdt) ? l.gdt.map(upgrade) : [] } : EMPTY_LAYOUT; // saved before GD&T: none; one-row frames: today's rows
  } catch {
    return EMPTY_LAYOUT;
  }
}

export function saveLayout(key, l) {
  try {
    if (Object.keys(l.texts).length || Object.keys(l.moves).length || l.gdt?.length) localStorage.setItem(key, JSON.stringify(l));
    else localStorage.removeItem(key);
  } catch {
    // storage full or blocked: the sheet still shows the change, it just is not kept
  }
}

/** One request entry per text: text null keeps the drawn text, so a moved label never changes its value. */
export function textEdits({ texts, moves }) {
  return [...new Set([...Object.keys(texts), ...Object.keys(moves)])].map((i) => ({
    i: Number(i),
    was: (texts[i] || moves[i]).was,
    text: texts[i] ? texts[i].text : null,
    dx: moves[i]?.dx || 0,
    dy: moves[i]?.dy || 0,
  }));
}

export const sameLayout = (a, b) => JSON.stringify(a) === JSON.stringify(b);
