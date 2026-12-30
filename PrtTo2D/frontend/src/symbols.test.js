import { expect, test } from 'bun:test';
import { NO_PREFS, TEXT_SYMBOLS, checkCustom, cleanPrefs, insertAt, printable, symbolBar } from './symbols.js';

test('a symbol goes in at the caret or over the selection', () => {
  expect(insertAt('Ø11 6.4', 4, 4, '↧')).toEqual({ text: 'Ø11 ↧6.4', caret: 5 });
  expect(insertAt('Ø11 DP6.4', 4, 6, '↧')).toEqual({ text: 'Ø11 ↧6.4', caret: 5 });
  expect(insertAt('6.6', undefined, undefined, '⌴')).toEqual({ text: '6.6⌴', caret: 4 }); // no caret yet: at the end
  expect(insertAt('6.6', 99, 99, '°')).toEqual({ text: '6.6°', caret: 4 });
});

test('every symbol is one character the server knows how to print', () => {
  expect(TEXT_SYMBOLS.every((s) => [...s.char].length === 1)).toBe(true);
  expect(new Set(TEXT_SYMBOLS.map((s) => s.char)).size).toBe(TEXT_SYMBOLS.length);
});

test('your own symbols: only what the PDF and DXF can print, no repeats', () => {
  expect(checkCustom('M6×1.0', 'Metric thread', [])).toBe('');
  expect(checkCustom('⌴Ø11', 'Counterbore 11', [])).toBe(''); // stroked symbols are fine inside
  expect(checkCustom('⊕', 'Something', [])).toContain('cannot be printed');
  expect(checkCustom('', 'Empty', [])).not.toBe('');
  expect(checkCustom('THRU ALL', '', [])).not.toBe('');
  expect(checkCustom('Ø', 'Diameter again', [])).toContain('already');
  expect(checkCustom('SR', 'Spherical radius', [{ char: 'SR', label: 'x' }])).toContain('already');
  expect(checkCustom('0123456789ABC', 'Too long', [])).not.toBe('');
  expect(printable('é') && printable('€') && !printable('⊕')).toBe(true);
});

test('the bar: built-ins not hidden, then your own; bad saved data is dropped', () => {
  const prefs = cleanPrefs({ hidden: ['℄', 'nope'], custom: [{ char: 'SR', label: 'Spherical radius' }, { char: '⊕', label: 'x' }, 5] });
  expect(prefs).toEqual({ hidden: ['℄'], custom: [{ char: 'SR', label: 'Spherical radius' }] });
  const bar = symbolBar(prefs);
  expect(bar.length).toBe(TEXT_SYMBOLS.length);
  expect(bar.at(-1)).toEqual({ char: 'SR', label: 'Spherical radius', custom: true });
  expect(bar.some((s) => s.char === '℄')).toBe(false);
  expect(cleanPrefs(null)).toEqual(NO_PREFS);
});
