import { useEffect, useRef, useState } from 'react';
import { Dialog, DialogHeader } from '@astryxdesign/core/Dialog';
import { HStack, Stack, VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { Button } from '@astryxdesign/core/Button';
import { TextInput } from '@astryxdesign/core/TextInput';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { NO_PREFS, TEXT_SYMBOLS, checkCustom, cleanPrefs, insertAt, symbolBar } from './symbols.js';
import { loadSymbols, saveSymbols } from './session.js';

/** Edit one sheet text: edit = {i, was, text} (was = the text the build drew). onSave gets the same shape.
 *  Only the text: where the label sits is the drag's business, so an edit never moves it.
 *  The symbol bar is SolidWorks' Add Symbol: it puts a drafting symbol at the caret. Customize hides built-in
 *  symbols and adds your own entries (kept in this browser). */
export default function TextEdit({ edit, onSave, onClose }) {
  const [form, setForm] = useState(edit);
  const field = useRef(null);
  const sel = useRef(null); // the caret when the input last lost focus: a symbol button takes the focus
  const [prefs, setPrefs] = useState(() => cleanPrefs(loadSymbols() || NO_PREFS));
  const [custom, setCustom] = useState(null); // the Customize panel: null closed, else the new entry { char, label }
  useEffect(() => {
    setForm(edit);
    sel.current = null;
    setCustom(null);
  }, [edit]);
  if (!edit || !form) return null;
  const set = (k) => (v) => setForm((f) => ({ ...f, [k]: v }));
  const save = (f) => onSave({ ...f, text: f.text.slice(0, 80) });
  const input = () => field.current?.querySelector('input');
  const keep = (p) => { setPrefs(p); saveSymbols(p); };
  const why = custom ? checkCustom(custom.char, custom.label, prefs.custom) : '';
  const addSymbol = (ch) => {
    const el = input();
    const [a, b] = sel.current || [el?.selectionStart, el?.selectionEnd];
    const { text, caret } = insertAt(form.text, a, b, ch);
    if (text.length > 80) return;
    set('text')(text);
    sel.current = [caret, caret];
    requestAnimationFrame(() => {
      el?.focus();
      el?.setSelectionRange(caret, caret);
    });
  };

  return (
    <Dialog isOpen onOpenChange={(open) => !open && onClose()} width={520} purpose="form">
      <DialogHeader
        title="Edit sheet text"
        subtitle="The change goes into the preview and the SVG, DXF, PDF and PRT downloads. A tolerance printed beside a value is its own text: click it to edit it. To move a label, drag it instead (or use the arrow keys); its position is kept when you edit the text."
        onOpenChange={(open) => !open && onClose()}
      />
      <Stack isScrollable padding={4} gap={4}>
        <Text type="supporting">Drawn as: {edit.was}</Text>
        <VStack gap={1} width="100%">
          <HStack gap={2} align="center" hAlign="between" width="100%">
            <Text type="label">Add symbol</Text>
            <Button size="sm" variant="ghost" label={custom ? 'Done customizing' : 'Customize'} onClick={() => setCustom(custom ? null : { char: '', label: '' })} />
          </HStack>
          <HStack gap={1} wrap="wrap" role="group" aria-label="Add symbol">
            {symbolBar(prefs).map((s) => (
              <Button key={s.char} size="sm" variant="secondary" label={s.char} aria-label={s.label} tooltip={s.label} onClick={() => addSymbol(s.char)} />
            ))}
          </HStack>
        </VStack>
        {custom && (
          <VStack gap={3} width="100%">
            <Text type="supporting">Untick a symbol to take it off the bar. Add your own: a symbol or a piece of text you use often. Kept in this browser.</Text>
            <HStack gap={3} wrap="wrap" role="group" aria-label="Built-in symbols on the bar">
              {TEXT_SYMBOLS.map((s) => (
                <CheckboxInput
                  key={s.char}
                  size="sm"
                  label={`${s.char} ${s.label}`}
                  value={!prefs.hidden.includes(s.char)}
                  onChange={(on) => keep({ ...prefs, hidden: on ? prefs.hidden.filter((c) => c !== s.char) : [...prefs.hidden, s.char] })}
                />
              ))}
            </HStack>
            {prefs.custom.length > 0 && (
              <VStack gap={1} width="100%">
                <Text type="label">Your symbols</Text>
                {prefs.custom.map((s) => (
                  <HStack key={s.char} gap={2} align="center" hAlign="between" width="100%">
                    <Text type="code">{s.char}  {s.label}</Text>
                    <Button size="sm" variant="ghost" label="Remove" tooltip={`Remove ${s.label}`} onClick={() => keep({ ...prefs, custom: prefs.custom.filter((c) => c.char !== s.char) })} />
                  </HStack>
                ))}
              </VStack>
            )}
            <HStack gap={2} align="end" wrap="wrap" width="100%">
              <TextInput label="Inserts" size="sm" width={120} value={custom.char} placeholder="e.g. M6×1.0" onChange={(v) => setCustom({ ...custom, char: v.slice(0, 12) })} />
              <TextInput
                label="Name"
                size="sm"
                width={170}
                value={custom.label}
                placeholder="e.g. Metric thread"
                onChange={(v) => setCustom({ ...custom, label: v.slice(0, 40) })}
              />
              <Button
                size="sm"
                variant="secondary"
                label="Add to bar"
                isDisabled={!!why}
                onClick={() => { keep({ ...prefs, custom: [...prefs.custom, { char: custom.char, label: custom.label.trim() }] }); setCustom({ char: '', label: '' }); }}
              />
              <Button size="sm" variant="ghost" label="Reset bar" tooltip="All built-in symbols back, your own removed" onClick={() => keep(NO_PREFS)} />
            </HStack>
            {custom.char && why && <Text type="supporting" role="status">{why}</Text>}
          </VStack>
        )}
        <VStack
          ref={(el) => {
            field.current = el;
            const i = el?.querySelector('input');
            if (i && !i.dataset.caret) {
              i.dataset.caret = '1'; // keep the caret when a symbol button takes the focus
              i.addEventListener('blur', () => { sel.current = [i.selectionStart, i.selectionEnd]; });
              i.addEventListener('focus', () => { sel.current = null; });
            }
          }}
          width="100%"
        >
          <TextInput label="Text" size="sm" value={form.text} onChange={(v) => { sel.current = null; set('text')(v.slice(0, 80)); }} width="100%" />
        </VStack>
        <HStack gap={2} width="100%" hAlign="end">
          <Button label="Restore original" variant="ghost" size="sm" onClick={() => save({ ...form, text: edit.was })} />
          <Button label="Hide text" variant="ghost" size="sm" onClick={() => save({ ...form, text: '' })} />
          <Button label="Cancel" variant="secondary" size="sm" onClick={onClose} />
          <Button label="Apply" variant="primary" size="sm" onClick={() => save(form)} isDisabled={!form.text.trim()} />
        </HStack>
      </Stack>
    </Dialog>
  );
}
