import { useEffect, useState } from 'react';
import { Dialog, DialogHeader } from '@astryxdesign/core/Dialog';
import { Table } from '@astryxdesign/core/Table';
import { HStack, Stack, VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { Button } from '@astryxdesign/core/Button';
import { TextInput } from '@astryxdesign/core/TextInput';
import { NumberInput } from '@astryxdesign/core/NumberInput';
import { Selector } from '@astryxdesign/core/Selector';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { Banner } from '@astryxdesign/core/Banner';
import { detailText } from './detail.js';

const MODES = ['CT', 'NCT', 'PROTO']; // the order the colour-coding sheet lists them
const KINDS = [
  { value: 'pm', label: '± tolerance (mm)' },
  { value: 'sr', label: 'Max steel removal / side (mm)' },
  { value: 'ref', label: 'Refer 2D drawing' },
];
const HEX = /^#[0-9a-f]{6}$/i;
const hex = (rgb) => `#${rgb.map((v) => v.toString(16).padStart(2, '0')).join('').toUpperCase()}`;
const blank = () => ({
  name: '', nx: null, rgb: '#', area: '', remark: '', functional: false,
  tol: { CT: { kind: 'pm', value: 0.01 }, NCT: { kind: 'pm', value: 0.01 }, PROTO: { kind: 'pm', value: 0.02 } },
});
// A table row back into form fields, for editing.
const fromRow = (c) => ({
  name: c.name, nx: c.nx, rgb: hex(c.rgb), area: c.area, remark: c.remark, functional: c.functional,
  tol: Object.fromEntries(MODES.map((m) => [m, { kind: c.tol[m].kind, value: c.tol[m].kind === 'ref' ? 0.01 : c.tol[m].value }])),
});
const status = (c) => (!c.builtin ? 'Added' : c.edited ? 'Edited' : null);

// The swatch shows the colour itself, so its background comes from the data, not from a theme token.
function Swatch({ color, label }) {
  return <Stack className="swatch" role="img" aria-label={label} style={{ backgroundColor: color }} />;
}

// Two pages in one dialog: the colour table, and the form that adds a colour or edits one.
export default function ColourTable({ isOpen, onOpenChange, onChanged }) {
  const [rows, setRows] = useState([]);
  const [page, setPage] = useState('table');
  const [form, setForm] = useState(blank);
  const [editing, setEditing] = useState(null); // the row being edited, or null when adding
  const [confirming, setConfirming] = useState(null); // key whose Delete / Reset was pressed once
  const [error, setError] = useState('');
  const [done, setDone] = useState('');
  const [saving, setSaving] = useState(false);
  const set = (key) => (v) => setForm((f) => ({ ...f, [key]: v }));
  const setTol = (m, key) => (v) => setForm((f) => ({ ...f, tol: { ...f.tol, [m]: { ...f.tol[m], [key]: v } } }));

  async function load() {
    try {
      const res = await fetch('/api/colours');
      const body = await res.json();
      if (!res.ok) throw new Error(detailText(body.detail) || 'Could not load the colour table.');
      setRows(body.colours);
    } catch (e) {
      setError(String(e.message || e));
    }
  }

  useEffect(() => {
    if (isOpen) load();
  }, [isOpen]);

  function openForm(row) {
    setForm(row ? fromRow(row) : blank());
    setEditing(row);
    setConfirming(null);
    setError('');
    setDone('');
    setPage('form');
  }

  function backToTable() {
    setPage('table');
    setEditing(null);
    setError('');
  }

  function close(open) {
    if (!open) backToTable();
    onOpenChange(open);
  }

  // One request for add (POST), save (PUT) and delete or reset (DELETE); errors show in the dialog.
  async function send(method, url, body) {
    setSaving(true);
    setError('');
    setDone('');
    try {
      const res = await fetch(url, {
        method,
        headers: body ? { 'Content-Type': 'application/json' } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      });
      const out = res.status === 204 ? {} : await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(detailText(out.detail) || 'The colour table was not changed.');
        return null;
      }
      return out;
    } catch (e) {
      setError(String(e));
      return null;
    } finally {
      setSaving(false);
    }
  }

  async function save() {
    const body = { ...form, nx: form.nx ?? 0 };
    const row = editing ? await send('PUT', `/api/colours/${editing.key}`, body) : await send('POST', '/api/colours', body);
    if (!row) return;
    setRows((r) => (editing ? r.map((x) => (x.key === editing.key ? row : x)) : [...r, row]));
    setDone(
      editing
        ? `${row.name} saved. The drawing on show is redrawn with it.`
        : `${row.name} added. Faces with this NX number take it now. For other faces, press Paint faces in the 3D view.`,
    );
    backToTable();
    onChanged?.();
  }

  async function remove(c) {
    if (!(await send('DELETE', `/api/colours/${c.key}`))) return;
    setConfirming(null);
    onChanged?.();
    await load(); // a reset row comes back with the colour-coding sheet's values
    setDone(
      c.builtin
        ? `${c.name} reset to the colour-coding sheet values.`
        : `${c.name} deleted. Faces in that colour now get the general tolerance.`,
    );
  }

  const columns = [
    { key: 'swatch', header: 'Colour', width: 72, renderCell: (c) => <Swatch color={hex(c.rgb)} label={`${c.name} swatch`} /> },
    {
      key: 'name',
      header: 'Name',
      renderCell: (c) => (
        <VStack gap={0}>
          <Text weight="semibold">{c.name}</Text>
          {status(c) && <Text type="supporting">{status(c)}</Text>}
        </VStack>
      ),
    },
    { key: 'nx', header: 'NX colour code', renderCell: (c) => <Text hasTabularNumbers>{c.nx}</Text> },
    {
      key: 'tol',
      header: 'Tolerance',
      renderCell: (c) => (
        <VStack gap={0}>
          {MODES.map((m) => (
            <Text key={m} type="supporting">{`${m}: ${c.tol[m].text}`}</Text>
          ))}
        </VStack>
      ),
    },
    { key: 'area', header: 'Applicable area' },
    { key: 'remark', header: 'Remarks' },
    {
      key: 'actions',
      header: 'Actions',
      width: 120,
      renderCell: (c) => {
        const undo = !c.builtin ? 'Delete' : c.edited ? 'Reset' : null; // a built-in never edited has nothing to undo
        return confirming === c.key ? (
          <VStack gap={1}>
            <Text type="supporting">{`${undo} ${c.name}?`}</Text>
            <Button size="sm" variant="destructive" label={undo} width="100%" onClick={() => remove(c)} isLoading={saving} />
            <Button size="sm" variant="ghost" label="Keep" width="100%" onClick={() => setConfirming(null)} isDisabled={saving} />
          </VStack>
        ) : (
          <VStack gap={1}>
            <Button size="sm" variant="secondary" label="Edit" width="100%" onClick={() => openForm(c)} isDisabled={saving} />
            {undo && <Button size="sm" variant="ghost" label={undo} width="100%" onClick={() => setConfirming(c.key)} isDisabled={saving} />}
          </VStack>
        );
      },
    },
  ];

  // Added colours on top, newest first: at the end of the table they are below the visible part.
  const shown = [...rows.filter((c) => !c.builtin).reverse(), ...rows.filter((c) => c.builtin)];
  const ready = form.name.trim() && form.nx && HEX.test(form.rgb) && form.area.trim();
  const banners = (
    <>
      {error && <Banner status="error" title="Not changed" description={error} isDismissable onDismiss={() => setError('')} />}
      {done && <Banner status="success" title="Colour table updated" description={done} isDismissable onDismiss={() => setDone('')} />}
    </>
  );

  if (page === 'form') {
    return (
      <Dialog isOpen={isOpen} onOpenChange={close} width={760} maxHeight="90dvh" purpose="form">
        <DialogHeader
          title={editing ? `Edit ${editing.name}` : 'Add a colour'}
          subtitle={
            editing?.builtin
              ? 'Built-in colour from the colour-coding sheet. Reset in the table brings its sheet values back.'
              : 'Faces in this colour get the tolerance of the drawing mode.'
          }
          onOpenChange={close}
        />
        <Stack isScrollable padding={4} gap={4}>
          {banners}
          <HStack gap={3} width="100%" align="end">
            <TextInput label="Name" size="sm" value={form.name} onChange={set('name')} placeholder="e.g. Purple" />
            <NumberInput label="NX colour code" size="sm" min={1} max={216} step={1} value={form.nx} onChange={set('nx')} />
          </HStack>
          <HStack gap={3} width="100%" align="end">
            <TextInput
              label="Colour (hex)"
              description="As the faces carry it in the STEP file"
              size="sm"
              value={form.rgb}
              onChange={(v) => set('rgb')(v.trim())}
              placeholder="#7F3FBF"
              status={form.rgb.length > 1 && !HEX.test(form.rgb) ? { type: 'error', message: 'Use #RRGGBB' } : undefined}
            />
            <Swatch color={HEX.test(form.rgb) ? form.rgb : 'transparent'} label="Colour preview" />
          </HStack>
          <HStack gap={3} width="100%">
            <TextInput label="Applicable area" size="sm" value={form.area} onChange={set('area')} placeholder="e.g. Wire cut pocket" />
            <TextInput label="Remarks" size="sm" value={form.remark} onChange={set('remark')} placeholder="Optional" />
          </HStack>
          <HStack gap={3} width="100%" align="start">
            {MODES.map((m) => (
              <VStack key={m} gap={2}>
                <Selector label={`${m} tolerance`} size="sm" value={form.tol[m].kind} onChange={(v) => setTol(m, 'kind')(v || 'pm')} options={KINDS} />
                {form.tol[m].kind !== 'ref' && (
                  <NumberInput label={`${m} value (mm)`} size="sm" min={0.0001} max={1} step={0.0005} value={form.tol[m].value} onChange={setTol(m, 'value')} />
                )}
              </VStack>
            ))}
          </HStack>
          <CheckboxInput
            label="Functional area"
            description="Dimensions touching this colour get their own tight tolerance instead of the general tolerance."
            value={form.functional}
            onChange={set('functional')}
            size="sm"
          />
          <HStack gap={2} hAlign="end" width="100%">
            <Button label="Cancel" variant="ghost" size="sm" onClick={backToTable} isDisabled={saving} />
            <Button
              label={editing ? 'Save changes' : 'Add colour'}
              variant="primary"
              size="sm"
              onClick={save}
              isDisabled={!ready || saving}
              isLoading={saving}
            />
          </HStack>
        </Stack>
      </Dialog>
    );
  }

  return (
    <Dialog isOpen={isOpen} onOpenChange={close} width={1180} maxHeight="90dvh">
      <DialogHeader
        title="Colour tolerances"
        subtitle="Guide lines to use insert colour code and its tolerance. Faces in these colours get the tolerance of the drawing mode."
        endContent={<Button size="sm" variant="primary" label="Add colour" onClick={() => openForm(null)} />}
        onOpenChange={close}
      />
      <Stack isScrollable padding={4} gap={4}>
        {banners}
        <Table data={shown} columns={columns} idKey="key" density="compact" dividers="grid" verticalAlign="middle" />
      </Stack>
    </Dialog>
  );
}
