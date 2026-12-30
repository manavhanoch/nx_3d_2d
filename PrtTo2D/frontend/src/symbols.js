// SolidWorks' Add Symbol for sheet text: the drafting symbols a hand edit can insert. The server prints each one
// (drawing.TEXT_SYMBOLS strokes the ones fonts lack), so this list and that one go together.
export const TEXT_SYMBOLS = [
  { char: 'Ø', label: 'Diameter' },
  { char: '±', label: 'Plus / minus' },
  { char: '°', label: 'Degree' },
  { char: '×', label: 'Times (4×)' },
  { char: '⌴', label: 'Counterbore / spotface' },
  { char: '⌵', label: 'Countersink' },
  { char: '↧', label: 'Depth' },
  { char: '□', label: 'Square' },
  { char: '⌒', label: 'Arc length' },
  { char: '℄', label: 'Centre line' },
];

/** Put s into text at the selection [start, end); returns the new text and where the caret goes. */
export function insertAt(text, start, end, s) {
  const a = Math.max(0, Math.min(start ?? text.length, text.length));
  const b = Math.max(a, Math.min(end ?? a, text.length));
  return { text: text.slice(0, a) + s + text.slice(b), caret: a + s.length };
}

// Customizing the bar, as SolidWorks lets you edit its symbol library: hide built-in symbols, add your own entries
// (a symbol or a snippet such as "M6×1.0" or "THRU ALL"). Kept in this browser (session.loadSymbols).
// shortcut: per browser, not shared with the team; move it to the server (like colours.json) when it must be shared.
export const NO_PREFS = { hidden: [], custom: [] };
export const MAX_TEXT = 12;
export const MAX_CUSTOM = 30;

// What the PDF can print: Helvetica's WinAnsi characters, plus the symbols drawing.TEXT_SYMBOLS strokes.
const WIN_ANSI_EXTRA = '€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ';
const STROKED = '⌴⌵↧□⌒℄';
export const printable = (ch) => {
  const c = ch.codePointAt(0);
  return (c >= 0x20 && c <= 0x7e) || (c >= 0xa0 && c <= 0xff) || WIN_ANSI_EXTRA.includes(ch) || STROKED.includes(ch);
};

/** Saved prefs, checked: anything malformed is dropped (it comes from localStorage). */
export function cleanPrefs(p) {
  const hidden = Array.isArray(p?.hidden) ? p.hidden.filter((c) => TEXT_SYMBOLS.some((s) => s.char === c)) : [];
  const custom = Array.isArray(p?.custom)
    ? p.custom.filter((s) => typeof s?.char === 'string' && typeof s?.label === 'string' && !checkCustom(s.char, s.label, [])).slice(0, MAX_CUSTOM)
    : [];
  return { hidden, custom };
}

/** Why a new entry cannot be added, or '' when it can. */
export function checkCustom(char, label, custom) {
  if (!char.trim()) return 'Enter the symbol or text it inserts.';
  if (char.length > MAX_TEXT) return `At most ${MAX_TEXT} characters.`;
  const bad = [...char].find((c) => !printable(c));
  if (bad) return `"${bad}" cannot be printed in the PDF or DXF: use letters, digits, Ø ± ° × or the drafting symbols.`;
  if (!label.trim() || label.length > 40) return 'Give it a name (up to 40 characters).';
  if (custom.some((s) => s.char === char) || TEXT_SYMBOLS.some((s) => s.char === char)) return 'That one is on the bar already.';
  if (custom.length >= MAX_CUSTOM) return `At most ${MAX_CUSTOM} of your own.`;
  return '';
}

/** The bar: the built-in symbols not hidden, then your own ({ char, label, custom: true }). */
export const symbolBar = (prefs) => [
  ...TEXT_SYMBOLS.filter((s) => !prefs.hidden.includes(s.char)),
  ...prefs.custom.map((s) => ({ ...s, custom: true })),
];
