import { useEffect, useRef, useState } from 'react';
import { Dialog, DialogHeader } from '@astryxdesign/core/Dialog';
import { HStack, Stack, VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { Icon } from '@astryxdesign/core/Icon';
import { TextInput } from '@astryxdesign/core/TextInput';
import { Selector } from '@astryxdesign/core/Selector';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { SegmentedControl, SegmentedControlItem } from '@astryxdesign/core/SegmentedControl';
import { DATUM, GDT_H, MODIFIERS, NEW_FORM, SYMBOLS, TOL, describe, frameCells, fromForm, modW, show, splitMods, textW, toForm, toggle, wire } from './gdt.js';

// The symbols' glyphs, drawn in currentColor like icons.jsx.
const GLYPHS = Object.fromEntries(SYMBOLS.map(({ value, d }) => [value, (props) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" {...props}>
    <path d={d} />
  </svg>
)]));
const SYMBOL_OPTIONS = SYMBOLS.map((s) => ({ value: s.value, label: s.label, icon: <Icon icon={GLYPHS[s.value]} size="sm" /> }));
const COLUMNS = [['tol1', 'Tolerance 1', 120], ['tol2', 'Tolerance 2', 110], ['d0', 'Primary', 84], ['d1', 'Secondary', 84], ['d2', 'Tertiary', 84]];
const upper = (v) => v.toUpperCase().replace(/[^A-Z\-()]/g, '').slice(0, 9);

/** The frame as it will print, drawn like drawing.gdt_frame (sheet mm, scaled up). */
function FramePreview({ entry }) {
  if (!entry) return <Text type="supporting">Fill in a tolerance (a number such as 0.02) to see the frame.</Text>;
  const H = GDT_H;
  if (entry.kind === 'datum') {
    const w = Math.max(H, 3 + textW(entry.letter));
    return (
      <svg viewBox={`-2 -2 ${w + 4} ${H + 14}`} height={110} role="img" aria-label={describe(entry)} fill="none" stroke="currentColor" strokeWidth={0.25}>
        <rect x={0} y={0} width={w} height={H} />
        <text x={w / 2} y={H / 2 + 1.1} fontSize={3} textAnchor="middle" fill="currentColor" stroke="none" fontFamily="Helvetica, Arial, sans-serif">{entry.letter}</text>
        <path d={`M${w / 2} ${H}V${H + 7.4}`} />
        <path d={`M${w / 2 - 1.5} ${H + 10}L${w / 2} ${H + 7.4}L${w / 2 + 1.5} ${H + 10}Z`} fill="currentColor" />
      </svg>
    );
  }
  const rows = frameCells(entry);
  const nr = rows.length;
  const one = entry.composite && nr > 1;
  const right = Math.max(...rows.map((r) => r.at(-1).x + r.at(-1).w));
  const height = nr * H + (entry.below ? 5 : 0);
  const glyph = (symbol, cy) => (
    <g transform={`translate(${H / 2 - 1.8} ${cy - 1.8}) scale(0.15)`} strokeWidth={1.6}>
      <path d={SYMBOLS.find((s) => s.value === symbol).d} />
    </g>
  );
  const textWithMods = (t, x, cy, middle) => {
    const [base, mods] = splitMods(t);
    const x0 = middle ? x - textW(t) / 2 : x;
    let cur = x0 + textW(base) + 0.5;
    return (
      <>
        <text x={x0} y={cy + 1.1} fontSize={3} fill="currentColor" stroke="none" fontFamily="Helvetica, Arial, sans-serif">{base}</text>
        {mods.map((m) => {
          const cx = cur + modW(m) / 2 - 0.4;
          cur += modW(m);
          return (
            <g key={`${m}${cx}`}>
              {m === 'ST' ? <path d={`M${cx - 2.5} ${cy}l1 -1.45h3l1 1.45l-1 1.45h-3z`} /> : <circle cx={cx} cy={cy} r={1.45} />}
              <text x={cx} y={cy + 0.75} fontSize={m === 'ST' ? 1.8 : 2.1} textAnchor="middle" fill="currentColor" stroke="none" fontFamily="Helvetica, Arial, sans-serif">{m}</text>
            </g>
          );
        })}
      </>
    );
  };
  return (
    <svg viewBox={`-1 -1 ${right + 2} ${height + 2}`} height={Math.min(140, 22 * (height + 2) / H)} role="img" aria-label={describe(entry)} fill="none" stroke="currentColor" strokeWidth={0.25}>
      {one && <rect x={0} y={0} width={H} height={nr * H} />}
      {one && glyph(entry.rows[0].symbol, (nr * H) / 2)}
      {rows.map((cells, k) => {
        const y = k * H;
        const cy = y + H / 2;
        const end = cells.at(-1).x + cells.at(-1).w;
        return (
          <g key={k}>
            <rect x={one ? H : 0} y={y} width={end - (one ? H : 0)} height={H} />
            {cells.slice(one ? 2 : 1).map((c) => <path key={c.x} d={`M${c.x} ${y}v${H}`} />)}
            {!one && glyph(entry.rows[k].symbol, cy)}
            {cells.filter((c) => c.kind !== 'symbol').map((c) => (
              <g key={`t${c.x}`}>{c.kind === 'tol' ? textWithMods(c.text, c.x + 1.5, cy) : textWithMods(c.text, c.x + c.w / 2, cy, true)}</g>
            ))}
          </g>
        );
      })}
      {entry.below && <text x={0} y={nr * H + 4} fontSize={3} fill="currentColor" stroke="none" fontFamily="Helvetica, Arial, sans-serif">{entry.below}</text>}
    </svg>
  );
}

/** SolidWorks-style GD&T: the Geometric Tolerance properties (material modifiers bar, frame rows of symbol,
 *  tolerance 1 and 2 and datums, composite frame, text below the frame, live preview) or a datum feature symbol.
 *  edit = null (closed), 'new', or the index of a placed one. items = the GD&T on this sheet.
 *  onPlace(entry, leader, index?) = place on the sheet by clicking (index: place that one again);
 *  onSave(index, entry) = keep its place, change what it says; onDelete(index). */
export default function GdtDialog({ edit, items, onPlace, onSave, onDelete, onEdit, onClose }) {
  const isNew = edit === 'new';
  const [form, setForm] = useState(NEW_FORM);
  const [active, setActive] = useState({ row: 0, col: 'tol1' }); // the field the modifier buttons write to
  const fields = useRef({});
  useEffect(() => {
    if (edit != null) {
      setForm(isNew ? NEW_FORM : toForm(items[edit]));
      setActive({ row: 0, col: 'tol1' });
    }
  }, [edit]); // eslint-disable-line react-hooks/exhaustive-deps -- reset when another one opens
  useEffect(() => {
    if (edit == null) return undefined;
    const onFocus = (e) => {
      const hit = Object.entries(fields.current).find(([, el]) => el?.contains(e.target));
      if (hit) {
        const [row, col] = hit[0].split(':');
        setActive({ row: Number(row), col });
      }
    };
    document.addEventListener('focusin', onFocus);
    return () => document.removeEventListener('focusin', onFocus);
  }, [edit]);
  if (edit == null || (!isNew && !items[edit])) return null;

  const set = (k) => (v) => setForm((f) => ({ ...f, [k]: v }));
  const get = (r, col) => (col.startsWith('d') ? r.datums[Number(col[1])] : r[col]);
  const put = (row, col, v) => setForm((f) => ({
    ...f,
    rows: f.rows.map((r, k) => (k !== row ? r : col.startsWith('d') ? { ...r, datums: r.datums.map((d, j) => (j === Number(col[1]) ? v : d)) } : { ...r, [col]: v })),
  }));
  const entry = fromForm(form);
  const placed = !isNew && items[edit];
  const leaderAdded = placed && form.leader && !placed.to; // a leader needs its arrow tip: click it on the sheet
  const nRows = form.two ? 2 : 1;
  const activeIsDatum = active.col.startsWith('d');
  const activeOn = active.row < nRows && (active.col !== 'tol2' || form.useTol2);
  const bad = (row, col) => {
    const v = get(form.rows[row], col);
    if (!v) return col === 'tol1';
    return !(col.startsWith('d') ? DATUM : TOL).test(v);
  };

  return (
    <Dialog isOpen onOpenChange={(open) => !open && onClose()} width={720} purpose="form">
      <DialogHeader
        title={isNew ? 'Geometric Tolerance' : 'Edit Geometric Tolerance'}
        subtitle="As in SolidWorks. Pick a field, then a modifier to add it there. Place it by clicking on the sheet: first the feature the leader points at, then where the frame goes. In Edit mode drag it to move it, or click it to change it."
        onOpenChange={(open) => !open && onClose()}
      />
      <Stack isScrollable padding={4} gap={4}>
        <SegmentedControl label="Annotation" value={form.kind} onChange={set('kind')} size="sm">
          <SegmentedControlItem value="frame" label="Geometric tolerance" />
          <SegmentedControlItem value="datum" label="Datum feature" />
        </SegmentedControl>

        {form.kind === 'frame' ? (
          <VStack gap={3} width="100%">
            <VStack gap={1}>
              <Text type="label">Material modifiers</Text>
              <HStack gap={1} wrap="wrap" role="group" aria-label="Material modifiers">
                {MODIFIERS.map((m) => {
                  const fits = activeOn && (activeIsDatum ? m.datum : true);
                  const value = get(form.rows[active.row], active.col) || '';
                  const on = fits && (m.prefix ? value.startsWith(m.value) && !(m.value === 'Ø' && value.startsWith('SØ')) : value.includes(`(${m.value})`));
                  return (
                    <Button
                      key={m.value}
                      size="sm"
                      label={m.glyph}
                      tooltip={fits ? m.label : `${m.label}: ${activeIsDatum ? 'a datum takes Ⓜ, Ⓛ or Ⓢ' : 'pick a field first'}`}
                      aria-label={m.label}
                      aria-pressed={on}
                      variant={on ? 'primary' : 'secondary'}
                      isDisabled={!fits}
                      onClick={() => put(active.row, active.col, toggle(value, m.value, activeIsDatum))}
                    />
                  );
                })}
              </HStack>
            </VStack>

            <HStack gap={4}>
              <CheckboxInput label="Tolerance 2" value={form.useTol2} onChange={set('useTol2')} size="sm" />
              <CheckboxInput label="Second frame" value={form.two} onChange={set('two')} size="sm" />
              <CheckboxInput label="Composite frame" value={form.composite} onChange={set('composite')} isDisabled={!form.two} size="sm" />
            </HStack>

            {form.rows.slice(0, nRows).map((r, k) => (
              <HStack key={k} gap={2} align="end" width="100%">
                <Selector
                  label={k ? 'Frame 2 symbol' : 'Symbol'}
                  isLabelHidden={k > 0}
                  value={r.symbol}
                  onChange={(v) => v && put(k, 'symbol', v)}
                  options={SYMBOL_OPTIONS}
                  renderValue={(o) => <Icon icon={GLYPHS[o.value]} size="sm" />}
                  isDisabled={k > 0 && form.composite}
                  size="sm"
                  width={76}
                />
                {COLUMNS.map(([col, label, width]) => (
                  <VStack key={col} gap={0} ref={(el) => { fields.current[`${k}:${col}`] = el; }}>
                    <TextInput
                      label={k ? `Frame 2 ${label.toLowerCase()}` : label}
                      isLabelHidden={k > 0}
                      size="sm"
                      width={width}
                      value={show(get(r, col))}
                      onChange={(v) => put(k, col, col.startsWith('d') ? upper(wire(v)) : wire(v).slice(0, 24))}
                      isDisabled={col === 'tol2' && !form.useTol2}
                      status={get(r, col) && bad(k, col) ? { type: 'error' } : undefined}
                      statusVariant="tooltip"
                    />
                  </VStack>
                ))}
              </HStack>
            ))}

            <TextInput label="Below frame" size="sm" value={form.below} onChange={(v) => set('below')(v.replace(/[\x00-\x1f]/g, '').slice(0, 60))} placeholder="e.g. 4X or ALL OVER" width="100%" />
          </VStack>
        ) : (
          <TextInput label="Datum letter" size="sm" value={form.letter} onChange={(v) => set('letter')(v.toUpperCase().replace(/[^A-Z]/g, '').slice(0, 2))} width={120} />
        )}

        <Card variant="muted" padding={3} width="100%">
          <VStack gap={2}>
            <Text type="label">Preview</Text>
            <FramePreview entry={entry} />
          </VStack>
        </Card>

        <CheckboxInput label="Leader to the feature" value={form.leader} onChange={set('leader')} size="sm" />

        <HStack gap={2} width="100%" hAlign="end">
          {!isNew && <Button label="Delete" variant="destructive" size="sm" onClick={() => onDelete(edit)} />}
          {!isNew && <Button label="Place again" variant="ghost" size="sm" isDisabled={!entry} onClick={() => onPlace(entry, form.leader, edit)} />}
          <Button label="Cancel" variant="secondary" size="sm" onClick={onClose} />
          {isNew || leaderAdded ? (
            <Button label="Place on sheet" variant="primary" size="sm" isDisabled={!entry} onClick={() => onPlace(entry, form.leader, isNew ? undefined : edit)} />
          ) : (
            <Button label="Apply" variant="primary" size="sm" isDisabled={!entry} onClick={() => onSave(edit, { ...entry, at: placed.at, ...(form.leader && placed.to ? { to: placed.to } : {}) })} />
          )}
        </HStack>

        {items.length > 0 && (
          <VStack gap={1} width="100%">
            <Text type="label">On this sheet</Text>
            {items.map((g, k) => (
              <HStack key={k} gap={2} align="center" hAlign="between" width="100%">
                <Text type="code" maxLines={1}>{k + 1}. {describe(g)}</Text>
                <HStack gap={1}>
                  <Button size="sm" variant="ghost" label="Edit" tooltip={`Edit ${describe(g)}`} isDisabled={k === edit} onClick={() => onEdit(k)} />
                  <Button size="sm" variant="ghost" label="Delete" tooltip={`Delete ${describe(g)}`} onClick={() => onDelete(k)} />
                </HStack>
              </HStack>
            ))}
          </VStack>
        )}
      </Stack>
    </Dialog>
  );
}
