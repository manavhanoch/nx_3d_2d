import { useEffect, useMemo, useRef, useState } from 'react';
import { TopNav } from '@astryxdesign/core/TopNav';
import { Heading } from '@astryxdesign/core/Heading';
import { Text } from '@astryxdesign/core/Text';
import { Button } from '@astryxdesign/core/Button';
import { ToggleButton } from '@astryxdesign/core/ToggleButton';
import { HStack, Stack, VStack } from '@astryxdesign/core/Stack';
import { FileInput } from '@astryxdesign/core/FileInput';
import { TextInput } from '@astryxdesign/core/TextInput';
import { Selector } from '@astryxdesign/core/Selector';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { Badge } from '@astryxdesign/core/Badge';
import { Banner } from '@astryxdesign/core/Banner';
import { Toolbar } from '@astryxdesign/core/Toolbar';
import { TabList, Tab } from '@astryxdesign/core/TabList';
import { Table, TableBody, TableCell, TableHeader, TableHeaderCell, TableRow } from '@astryxdesign/core/Table';
import SheetPreview from './SheetPreview.jsx';
import { detailText } from './detail.js';
import { exportTables, filterRows, reviewRows, STATUS_LABEL, toCsv, tolText } from './sheetReview.js';

const STATUSES = [
  { value: 'all', label: 'All statuses' },
  { value: 'review', label: 'Needs review' },
  { value: 'confirmed', label: 'Confirmed' },
  { value: 'missed', label: 'Missed' },
];
const BADGE = { confirmed: 'success', review: 'warning', missed: 'info' };
const BALLOON = { confirmed: '#15803D', review: '#B45309', missed: '#0369A1' }; // success / warning / info in the theme
const NOT_DIMS = new Set(['Read from', 'Dimensions', 'All text']); // everything else goes on Notes & Title Block

const num = (v) => (Number.isFinite(+v) ? +v : 0); // a place drawn into SVG markup is always a plain number
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

/** The sheet frame: an SVG upload is shown as itself (an <img>-safe <image>, its scripts never run); PDF and DXF have
 *  no renderer here, so their texts are drawn where the sheet prints them. flip turns sheet mm (y up) into SVG y. */
function frameOf(read, url) {
  if (read.view) {
    const [x, y, w, h] = read.view;
    return { box: [x, y, w, h], flip: h, under: `<image href="${url}" x="${x}" y="${y}" width="${w}" height="${h}"/>` };
  }
  // shortcut: PDF / DXF linework is not drawn (texts only), render the page on the server if the lines are needed.
  const all = read.sheets.find((s) => s.name === 'All text');
  const h = all?.header || [];
  const [t, x, y, size, rot] = ['Text', 'Sheet X (mm)', 'Sheet Y (mm)', 'Height (mm)', 'Rotation (°)'].map((n) => h.indexOf(n));
  const rows = all?.rows || [];
  const xs = rows.map((r) => num(r[x]));
  const ys = rows.map((r) => num(r[y]));
  // reduce, not Math.min(...xs): spreading 100k+ texts overflows the call stack
  const [x0, x1, y0, y1] = [xs.reduce((a, b) => Math.min(a, b), 0) - 10, xs.reduce((a, b) => Math.max(a, b), 100) + 30,
    ys.reduce((a, b) => Math.min(a, b), 0) - 10, ys.reduce((a, b) => Math.max(a, b), 50) + 10];
  const texts = rows
    .map((r, i) => `<text x="${xs[i]}" y="${-ys[i]}" font-size="${num(r[size]) || 2.5}" transform="rotate(${-num(r[rot])} ${xs[i]} ${-ys[i]})">${esc(r[t])}</text>`)
    .join('');
  return { box: [x0, -y1, x1 - x0, y1 - y0], flip: 0, under: `<g fill="#52525B" font-family="Fira Code, monospace">${texts}</g>` };
}

/** Page 2, route #/drawing-to-excel: review a 2D sheet made here (SVG, DXF or PDF), then export it to Excel or CSV. */
export default function ExcelPage({ onActive }) {
  const [file, setFile] = useState(null);
  const [url, setUrl] = useState('');
  const [read, setRead] = useState(null); // POST /api/sheet-read
  const [rows, setRows] = useState([]);
  const [selected, setSelected] = useState(() => new Set());
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [tab, setTab] = useState('dims');
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState('all');
  const [showValues, setShowValues] = useState(false);
  const [balloons, setBalloons] = useState(true);
  const [marking, setMarking] = useState(false);
  const [zoom, setZoom] = useState(100);
  const sheetRef = useRef(null);
  const hostRef = useRef(null);
  const downAt = useRef(null);

  async function choose(next) {
    setFile(next);
    setRead(null);
    setRows([]);
    setSelected(new Set());
    setError('');
    setMarking(false);
    setUrl((old) => (old && URL.revokeObjectURL(old), next ? URL.createObjectURL(next) : ''));
    onActive?.(null);
    if (!next) return;
    if (!/\.(svg|dxf|pdf)$/i.test(next.name)) return setError('Choose an .svg, .dxf or .pdf sheet.');
    setBusy('Reading the sheet…');
    try {
      const fd = new FormData();
      fd.append('file', next);
      const res = await fetch('/api/sheet-read', { method: 'POST', body: fd });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) return setError(detailText(body.detail) || 'Could not read the sheet. Check it is a sheet exported here, then try again.');
      const found = reviewRows(body);
      setRead(body);
      setRows(found);
      onActive?.({ name: next.name, kind: body.kind.toUpperCase(), source: body.source, dims: found.length });
    } catch (e) {
      setError(`Could not reach the server: ${e}. Try again.`);
    } finally {
      setBusy('');
    }
  }

  const shown = useMemo(() => filterRows(rows, query, status), [rows, query, status]);
  const counts = useMemo(() => ({
    confirmed: rows.filter((r) => r.status === 'confirmed').length,
    review: rows.filter((r) => r.status !== 'confirmed').length,
  }), [rows]);
  const frame = useMemo(() => (read ? frameOf(read, url) : null), [read, url]);

  // The sheet with its balloons: green confirmed, orange needs review, blue marked missed; a selected one gets a ring.
  const svg = useMemo(() => {
    if (!frame) return '';
    const [bx, by, bw, bh] = frame.box;
    const r = Math.max(bw, bh) / 110;
    const marks = balloons
      ? rows.filter((d) => d.x != null && d.y != null).map((d) => {
          const [cx, cy] = [num(d.x), frame.flip - num(d.y)];
          const on = selected.has(d.id);
          return `<g data-b="${d.id}" style="cursor:pointer">` +
            (on ? `<circle cx="${cx}" cy="${cy}" r="${r * 1.6}" fill="#4ADE80" fill-opacity="0.35" stroke="#15803D" stroke-width="${r / 5}"/>` : '') +
            `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${BALLOON[d.status]}" stroke="#FFFFFF" stroke-width="${r / 6}"/>` +
            `<text x="${cx}" y="${cy}" font-size="${r * 1.05}" text-anchor="middle" dominant-baseline="central" fill="#FFFFFF" font-family="Fira Code, monospace" font-weight="600">${d.id}</text>` +
            (showValues && d.text ? `<text x="${cx + r * 1.4}" y="${cy}" font-size="${r * 1.1}" dominant-baseline="central" fill="#18181B" font-family="Fira Code, monospace">${esc(d.text)}</text>` : '') +
            '</g>';
        }).join('')
      : '';
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${bx} ${by} ${bw} ${bh}" role="img" aria-label="${esc(file?.name || 'Sheet')} with dimension balloons">` +
      `<rect x="${bx}" y="${by}" width="${bw}" height="${bh}" fill="#FFFFFF"/>${frame.under}${marks}</svg>`;
  }, [frame, rows, selected, balloons, showValues, file]);

  const toggle = (id, only = false) =>
    setSelected((s) => {
      const n = only ? new Set() : new Set(s);
      if (!only && n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const setStatusOf = (ids, to) => setRows((all) => all.map((r) => (ids.has(r.id) ? { ...r, status: to } : r)));
  const remove = (id) => {
    setRows((all) => all.filter((r) => r.id !== id));
    setSelected((s) => new Set([...s].filter((x) => x !== id)));
  };

  // A click on the sheet (not a pan): a balloon selects its row; with Mark missed on, empty sheet adds a row there.
  function onSheetClick(e) {
    const d = downAt.current;
    if (!d || Math.hypot(e.clientX - d[0], e.clientY - d[1]) > 4) return;
    const b = document.elementFromPoint(e.clientX, e.clientY)?.closest('[data-b]');
    if (b) {
      const id = Number(b.dataset.b);
      toggle(id, !(e.ctrlKey || e.metaKey || e.shiftKey));
      setTab('dims');
      document.getElementById(`dim-row-${id}`)?.scrollIntoView({ block: 'nearest' });
      return;
    }
    const el = hostRef.current?.querySelector('svg');
    if (!marking || !el) return;
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(el.getScreenCTM().inverse());
    const id = rows.reduce((m, r) => Math.max(m, r.id), 0) + 1;
    setRows((all) => [...all, { id, view: '', kind: 'Missed', feature: '', nominal: '', upper: null, lower: null, qty: 1, note: 'Marked missed on the sheet', text: '', x: +p.x.toFixed(2), y: +(frame.flip - p.y).toFixed(2), conf: 'Manual', status: 'missed' }]);
    setSelected(new Set([id]));
  }

  async function exportExcel() {
    setBusy('Writing the workbook…');
    setError('');
    try {
      const res = await fetch('/api/tables-to-excel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: file.name, sheets: exportTables(read, rows) }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        return setError(detailText(body.detail) || 'Could not write the workbook. Try again.');
      }
      download(await res.blob(), /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') || '')?.[1] || 'sheet.xlsx');
    } catch (e) {
      setError(`Could not reach the server: ${e}. Try again.`);
    } finally {
      setBusy('');
    }
  }

  const exportCsv = () => download(new Blob([toCsv(rows)], { type: 'text/csv' }), `${file.name.replace(/\.[^.]+$/, '')}_dimensions.csv`);
  const allShown = shown.length > 0 && shown.every((r) => selected.has(r.id));
  const groups = [
    ['Needs review', 'verify values read from layout or text, and the ones marked missed', shown.filter((r) => r.status !== 'confirmed')],
    ['Confirmed', '', shown.filter((r) => r.status === 'confirmed')],
  ];

  const row = (r) => (
    <TableRow key={r.id} id={`dim-row-${r.id}`} className={selected.has(r.id) ? 'dim-row is-selected' : 'dim-row'}>
      <TableCell>
        <CheckboxInput label={`Select dimension ${r.id}`} isLabelHidden value={selected.has(r.id)} onChange={() => toggle(r.id)} size="sm" />
      </TableCell>
      <TableCell>
        <Button size="sm" variant="ghost" label={String(r.id).padStart(2, '0')} tooltip="Show this balloon" onClick={() => toggle(r.id, true)} />
      </TableCell>
      <TableCell>{r.view || '—'}</TableCell>
      <TableCell>{r.feature || r.kind}</TableCell>
      <TableCell>
        {r.status === 'missed' ? (
          <TextInput label={`Nominal of dimension ${r.id}`} isLabelHidden size="sm" value={String(r.nominal ?? '')} placeholder="Type value"
            onChange={(v) => setRows((all) => all.map((x) => (x.id === r.id ? { ...x, nominal: v } : x)))} />
        ) : (
          <Text type="code">{r.nominal ?? r.text}</Text>
        )}
      </TableCell>
      <TableCell><Text type="code">{tolText(r)}</Text></TableCell>
      <TableCell>{r.qty}</TableCell>
      <TableCell>{r.note || '—'}</TableCell>
      <TableCell><Text color={r.status === 'confirmed' ? 'success' : 'warning'}>{r.conf}</Text></TableCell>
      <TableCell><Badge variant={BADGE[r.status]} label={STATUS_LABEL[r.status]} /></TableCell>
      <TableCell>
        <HStack gap={1}>
          {r.status !== 'confirmed' && <Button size="sm" variant="ghost" label="Confirm" onClick={() => setStatusOf(new Set([r.id]), 'confirmed')} />}
          <Button size="sm" variant="ghost" label="Delete" tooltip={`Delete dimension ${r.id} from the export`} onClick={() => remove(r.id)} />
        </HStack>
      </TableCell>
    </TableRow>
  );

  return (
    <Stack className="page" width="100%" gap={0}>
      <TopNav
        label="Drawing to Excel"
        heading={
          <HStack gap={3} align="center">
            <Heading level={1}>Drawing to Excel</Heading>
            {file && <Text type="code" color="secondary" maxLines={1}>{file.name}</Text>}
          </HStack>
        }
        endContent={
          <HStack gap={2} align="center">
            <Stack className="upload-2d" padding={0}>
              <FileInput label="Upload 2D sheet" isLabelHidden accept=".svg,.dxf,.pdf" value={file} onChange={choose} isDisabled={!!busy}
                placeholder="Upload 2D (SVG, DXF, PDF)" size="sm" />
            </Stack>
            <Button size="sm" variant="secondary" label="CSV" tooltip="Download the reviewed dimensions as CSV" isDisabled={!read || !!busy} onClick={exportCsv} />
            <Button size="sm" variant="primary" label="Export Excel" isDisabled={!read || !!busy} isLoading={busy === 'Writing the workbook…'} onClick={exportExcel} />
          </HStack>
        }
      />
      {error && (
        <Stack padding={2} width="100%">
          <Banner status="error" title="Something went wrong" description={error} isDismissable onDismiss={() => setError('')} />
        </Stack>
      )}
      <HStack as="main" className="workspace" gap={0} width="100%">
        <Stack as="section" aria-label="Drawing" className="pane xl-sheet" gap={0} padding={0}>
          <Toolbar
            label="Drawing tools"
            size="sm"
            dividers={['bottom']}
            startContent={
              <HStack gap={1} align="center">
                <ToggleButton size="sm" label="Balloon values" isPressed={showValues} onPressedChange={setShowValues} isDisabled={!read} />
                <ToggleButton size="sm" label={balloons ? 'Balloons on' : 'Balloons off'} isPressed={balloons} onPressedChange={setBalloons} isDisabled={!read} />
                <ToggleButton size="sm" label="Mark missed" tooltip="Click the sheet where a dimension was not found" isPressed={marking} onPressedChange={setMarking} isDisabled={!read} />
              </HStack>
            }
            endContent={
              <HStack gap={1} align="center">
                <Button size="sm" variant="ghost" label="Fit" isDisabled={!svg} onClick={() => sheetRef.current?.fit()} />
                <Button size="sm" variant="ghost" label="Zoom out" isDisabled={!svg} onClick={() => sheetRef.current?.zoomOut()} />
                <Text type="code" hasTabularNumbers>{zoom}%</Text>
                <Button size="sm" variant="ghost" label="Zoom in" isDisabled={!svg} onClick={() => sheetRef.current?.zoomIn()} />
              </HStack>
            }
          />
          <Stack ref={hostRef} className={marking ? 'pane-body dotted is-marking' : 'pane-body dotted'} padding={0} width="100%" height="100%"
            onPointerDownCapture={(e) => (downAt.current = [e.clientX, e.clientY])} onClick={onSheetClick}>
            <SheetPreview svg={svg} apiRef={sheetRef} onZoom={setZoom} />
            {!svg && (
              <VStack className="empty" gap={2} hAlign="center">
                <Heading level={3}>{busy || 'No drawing loaded'}</Heading>
                <Text type="supporting" justify="center">
                  {busy ? 'This takes a second.' : 'Upload a 2D sheet exported from the 3D to 2D Drawing page (SVG, DXF or PDF). Nothing has been converted yet.'}
                </Text>
              </VStack>
            )}
            {marking && (
              <HStack className="readout" gap={3} align="center">
                <Text type="code" color="accent">Mark missed · click the sheet where a dimension is missing</Text>
              </HStack>
            )}
          </Stack>
        </Stack>

        <Stack as="section" aria-label="Extracted data" className="pane xl-data" gap={0} padding={0}>
          <HStack className="xl-summary" gap={4} align="center" hAlign="between" width="100%">
            <HStack gap={4} align="center">
              <Text weight="semibold">Found: {rows.length}</Text>
              <Text color="success" weight="semibold">● Confirmed: {counts.confirmed}</Text>
              <Text color="warning" weight="semibold">● Needs review: {counts.review}</Text>
            </HStack>
            <TabList value={tab} onChange={setTab} size="sm">
              <Tab value="dims" label="Dimensions" />
              <Tab value="notes" label="Notes & Title Block" />
            </TabList>
          </HStack>
          {read && read.source !== 'tags' && (
            <Stack padding={2}>
              <Banner status="warning" title="Values read without Drawing Studio labels" description={read.how} />
            </Stack>
          )}
          {tab === 'dims' ? (
            <>
              <HStack className="xl-filters" gap={2} align="center" width="100%">
                <TextInput label="Search dimensions" isLabelHidden size="sm" value={query} onChange={setQuery} placeholder="Search number, view, nominal, note…" width="100%" />
                <Stack className="fixed" padding={0}>
                  <Selector label="Status" isLabelHidden size="sm" value={status} onChange={(v) => setStatus(v || 'all')} options={STATUSES} />
                </Stack>
                <Stack className="fixed" padding={0}>
                  <Button size="sm" variant="secondary" label={`Confirm selected (${selected.size})`} isDisabled={!selected.size}
                    onClick={() => setStatusOf(selected, 'confirmed')} />
                </Stack>
              </HStack>
              <Stack className="xl-table" isScrollable padding={0}>
                <Table density="compact" hasHover>
                  <TableHeader>
                    <TableRow>
                      <TableHeaderCell>
                        <CheckboxInput label="Select all shown" isLabelHidden size="sm" value={allShown} isDisabled={!shown.length}
                          onChange={() => setSelected(allShown ? new Set() : new Set(shown.map((r) => r.id)))} />
                      </TableHeaderCell>
                      {['#', 'View', 'Type', 'Nominal', 'Tol (+ / −)', 'Qty', 'GD&T / Notes', 'Conf.', 'Status', 'Actions'].map((h) => (
                        <TableHeaderCell key={h}>{h}</TableHeaderCell>
                      ))}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {groups.map(([name, hint, list]) =>
                      list.length ? [
                        <TableRow key={name} className={name === 'Confirmed' ? 'group-row' : 'group-row is-review'}>
                          <TableCell colSpan={11}><Text weight="semibold">{name} ({list.length}){hint && ` — ${hint}`}</Text></TableCell>
                        </TableRow>,
                        ...list.map(row),
                      ] : null,
                    )}
                    {!shown.length && (
                      <TableRow>
                        <TableCell colSpan={11}>
                          <Text type="supporting">{read ? 'No dimensions match the search and status.' : 'Dimensions read from the sheet appear here.'}</Text>
                        </TableCell>
                      </TableRow>
                    )}
                  </TableBody>
                </Table>
              </Stack>
            </>
          ) : (
            <Stack className="xl-table" isScrollable padding={4} gap={4}>
              {read?.sheets.filter((s) => !NOT_DIMS.has(s.name)).map((s) => (
                <VStack key={s.name} gap={2}>
                  <Heading level={3}>{s.name}</Heading>
                  <Table density="compact">
                    <TableHeader>
                      <TableRow>{s.header.map((h) => <TableHeaderCell key={h}>{h}</TableHeaderCell>)}</TableRow>
                    </TableHeader>
                    <TableBody>
                      {s.rows.map((r, i) => <TableRow key={i}>{r.map((c, j) => <TableCell key={j}>{c ?? ''}</TableCell>)}</TableRow>)}
                    </TableBody>
                  </Table>
                </VStack>
              ))}
              {(!read || !read.sheets.some((s) => !NOT_DIMS.has(s.name))) && (
                <Text type="supporting">{read ? 'This sheet has no title block, notes or tables that could be read.' : 'The title block and notes read from the sheet appear here.'}</Text>
              )}
            </Stack>
          )}
        </Stack>
      </HStack>
    </Stack>
  );
}
