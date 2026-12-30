// GD&T as SolidWorks places it on a drawing: feature control frames and datum feature symbols (app.Gdt on the server).
// The 14 characteristic symbols (value = drawing.GDT_SYMBOLS key), with a 24 x 24 glyph for the picker.

export const SYMBOLS = [
  { value: 'straightness', label: 'Straightness', d: 'M3 12h18' },
  { value: 'flatness', label: 'Flatness', d: 'M3 17h13l5-10H8z' },
  { value: 'circularity', label: 'Circularity', d: 'M4 12a8 8 0 1 0 16 0a8 8 0 1 0-16 0' },
  { value: 'cylindricity', label: 'Cylindricity', d: 'M7 12a5 5 0 1 0 10 0a5 5 0 1 0-10 0M4 20 11 3M13 21l7-17' },
  { value: 'line_profile', label: 'Profile of a line', d: 'M3 17a9 9 0 0 1 18 0' },
  { value: 'surface_profile', label: 'Profile of a surface', d: 'M3 17a9 9 0 0 1 18 0z' },
  { value: 'angularity', label: 'Angularity', d: 'M21 19H3l16-14' },
  { value: 'perpendicularity', label: 'Perpendicularity', d: 'M3 20h18M12 20V3' },
  { value: 'parallelism', label: 'Parallelism', d: 'M4 20 10 4M14 20l6-16' },
  { value: 'position', label: 'Position', d: 'M7 12a5 5 0 1 0 10 0a5 5 0 1 0-10 0M2 12h20M12 2v20' },
  { value: 'concentricity', label: 'Concentricity', d: 'M8 12a4 4 0 1 0 8 0a4 4 0 1 0-8 0M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0' },
  { value: 'symmetry', label: 'Symmetry', d: 'M2 12h20M6 6h12M6 18h12' },
  { value: 'circular_runout', label: 'Circular runout', d: 'M5 21 19 3M13 4l6-1-1 6' },
  { value: 'total_runout', label: 'Total runout', d: 'M3 21 10 3M6 4l4-1v4M12 21l7-18M15 4l4-1v4M3 21h9' },
];

// SolidWorks' Material Modifiers bar. In a request a modifier is "(M)" after the value (drawing.GDT_MODIFIERS);
// the dialog shows it as its symbol. Ø and SØ go before the value; datums take M, L or S only.
export const MODIFIERS = [
  { value: 'Ø', glyph: 'Ø', label: 'Diameter', prefix: true },
  { value: 'SØ', glyph: 'SØ', label: 'Spherical diameter', prefix: true },
  { value: 'M', glyph: 'Ⓜ', label: 'Maximum material condition (MMC)', datum: true },
  { value: 'L', glyph: 'Ⓛ', label: 'Least material condition (LMC)', datum: true },
  { value: 'S', glyph: 'Ⓢ', label: 'Regardless of feature size (RFS)', datum: true },
  { value: 'T', glyph: 'Ⓣ', label: 'Tangent plane' },
  { value: 'F', glyph: 'Ⓕ', label: 'Free state' },
  { value: 'P', glyph: 'Ⓟ', label: 'Projected tolerance zone' },
  { value: 'ST', glyph: '⟨ST⟩', label: 'Statistical' },
  { value: 'U', glyph: 'Ⓤ', label: 'Unequally disposed profile' },
];
const MODS = MODIFIERS.filter((m) => !m.prefix);

/** "Ø0.02(M)" -> "Ø0.02Ⓜ", for the dialog's fields; wire() is the way back. */
export const show = (t) => MODS.reduce((s, m) => s.replaceAll(`(${m.value})`, m.glyph), t);
export const wire = (t) => MODS.reduce((s, m) => s.replaceAll(m.glyph, `(${m.value})`), t).replace(/\s+/g, '');

/** A modifier button pressed for a field (in request form): Ø/SØ set or clear the prefix, a datum keeps one
 *  modifier, any other modifier is added after the value or taken off when it is there already. */
export function toggle(t, mod, isDatum) {
  const m = MODIFIERS.find((x) => x.value === mod);
  if (m.prefix) {
    const rest = t.replace(/^(SØ|Ø)/, '');
    return t.startsWith(mod) && !(mod === 'Ø' && t.startsWith('SØ')) ? rest : mod + rest;
  }
  const tag = `(${mod})`;
  if (isDatum) return t.replace(/\([MLS]\)$/, '') + (t.endsWith(tag) ? '' : tag);
  return t.includes(tag) ? t.replace(tag, '') : t + tag;
}

export const SHEET = { w: 914.4, h: 609.6 }; // sheet mm (drawing.W_SHEET, H_SHEET): placements are kept on it
const clamp = (v, hi) => Math.round(Math.max(0, Math.min(hi, v)) * 100) / 100;
export const onSheet = ([x, y]) => [clamp(x, SHEET.w), clamp(y, SHEET.h)];

// The server's patterns (app.GDT_TOL, app.GdtDatum).
export const TOL = /^(SØ|Ø)?([0-9]+([.,][0-9]+)?|[.,][0-9]+)(\((M|L|S|T|F|P|ST|U)\))*$/;
export const DATUM = /^[A-Z]{1,2}(-[A-Z]{1,2})?(\([MLS]\))?$/;
const LETTER = /^[A-Z]{1,2}$/;

const ROW = { symbol: 'position', tol1: '', tol2: '', datums: ['', '', ''] };

/** The form (GdtDialog) -> one request entry without its placement; null when it is not complete. */
export function fromForm(f) {
  if (f.kind === 'datum') return LETTER.test(f.letter) ? { kind: 'datum', letter: f.letter } : null;
  const rows = f.rows.slice(0, f.two ? 2 : 1).map((r) => ({
    symbol: r.symbol,
    tol1: r.tol1,
    tol2: f.useTol2 ? r.tol2 : '',
    datums: r.datums.filter(Boolean),
  }));
  const ok = rows.every((r) => TOL.test(r.tol1) && (!r.tol2 || TOL.test(r.tol2)) && r.datums.every((d) => DATUM.test(d)));
  return ok ? { kind: 'frame', rows, composite: !!(f.two && f.composite), below: f.below.trim() } : null;
}

/** A request entry -> the form, to edit it. */
export function toForm(g) {
  g = upgrade(g);
  const rows = [0, 1].map((k) => {
    const r = g.rows?.[k] || { ...ROW, symbol: g.rows?.[0]?.symbol || 'position' };
    return { symbol: r.symbol, tol1: r.tol1 || '', tol2: r.tol2 || '', datums: [0, 1, 2].map((j) => r.datums?.[j] || '') };
  });
  return {
    kind: g.kind,
    rows,
    two: (g.rows?.length || 0) > 1,
    useTol2: !!g.rows?.some((r) => r.tol2),
    composite: !!g.composite,
    below: g.below || '',
    letter: g.letter || 'A',
    leader: !!g.to,
  };
}

/** A frame saved before frames had rows ({symbol, tol, dia, mod, datums}) -> today's shape. */
export function upgrade(g) {
  if (g?.kind !== 'frame' || g.rows) return g;
  const { symbol, tol, dia, mod, datums, ...rest } = g;
  return { ...rest, rows: [{ symbol, tol1: (dia ? 'Ø' : '') + tol + (mod ? `(${mod})` : ''), tol2: '', datums: datums || [] }], composite: false, below: '' };
}

export const NEW_FORM = toForm({ kind: 'frame', rows: [{ symbol: 'position', tol1: 'Ø0.02(M)', datums: ['A', 'B', 'C'] }], to: [0, 0] });

/** One line for a list: "Position Ø0.02Ⓜ | A | B | C" (a second frame after " / "), or "Datum A". */
export function describe(g) {
  g = upgrade(g);
  if (g.kind === 'datum') return `Datum ${g.letter}`;
  const name = (v) => SYMBOLS.find((x) => x.value === v)?.label || v;
  return g.rows
    .map((r, k) => [`${k && g.composite ? '' : `${name(r.symbol)} `}${show(r.tol1)}`, ...(r.tol2 ? [show(r.tol2)] : []), ...r.datums.map(show)].join(' | '))
    .join(' / ') + (g.below ? ` — ${g.below}` : '');
}

// Text widths for the dialog's preview, as Helvetica at the sheet's 3 mm (drawing.GDT_TEXT): the frame is laid
// out the way drawing.gdt_frame lays it out.
export const GDT_H = 6;
const EM = 3;
const W = (t) => [...t].reduce((w, c) => w + (/[0-9]/.test(c) ? 0.556 : /[.,]/.test(c) ? 0.278 : c === '-' ? 0.333 : c === 'Ø' ? 0.778 : 0.7), 0) * EM;
const modW = (m) => (m === 'ST' ? 5.6 : 3.6);
export function splitMods(t) {
  const i = t.indexOf('(');
  return i < 0 ? [t, []] : [t.slice(0, i), [...t.slice(i).matchAll(/\(([A-Z]+)\)/g)].map((m) => m[1])];
}
export const textW = (t) => {
  const [base, mods] = splitMods(t);
  return W(base) + (mods.length ? 0.5 + mods.reduce((s, m) => s + modW(m), 0) : 0);
};
export { modW };

/** The cells of each row of a frame entry, in mm from its left edge: [{ x, w, kind, text }]. */
export function frameCells(g) {
  return g.rows.map((r) => {
    const tols = [r.tol1, r.tol2].filter(Boolean);
    const widths = [GDT_H, ...tols.map((t) => 3 + textW(t)), ...r.datums.map((d) => Math.max(GDT_H, 3 + textW(d)))];
    const kinds = ['symbol', ...tols.map(() => 'tol'), ...r.datums.map(() => 'datum')];
    const texts = [r.symbol, ...tols, ...r.datums];
    let x = 0;
    return widths.map((w, k) => {
      const c = { x, w, kind: kinds[k], text: texts[k] };
      x += w;
      return c;
    });
  });
}
