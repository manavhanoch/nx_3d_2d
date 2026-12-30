import { useEffect, useMemo, useRef, useState } from 'react';
import { Icon } from '@astryxdesign/core/Icon';
import { TopNav } from '@astryxdesign/core/TopNav';
import { Heading } from '@astryxdesign/core/Heading';
import { Text } from '@astryxdesign/core/Text';
import { Button } from '@astryxdesign/core/Button';
import { HStack, Stack, VStack } from '@astryxdesign/core/Stack';
import { Item } from '@astryxdesign/core/Item';
import { FileInput } from '@astryxdesign/core/FileInput';
import { Selector } from '@astryxdesign/core/Selector';
import { SegmentedControl, SegmentedControlItem } from '@astryxdesign/core/SegmentedControl';
import { TextInput } from '@astryxdesign/core/TextInput';
import { NumberInput } from '@astryxdesign/core/NumberInput';
import { Banner } from '@astryxdesign/core/Banner';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { Toolbar } from '@astryxdesign/core/Toolbar';
import Viewer from './Viewer.jsx';
import SheetPreview from './SheetPreview.jsx';
import ColourTable from './ColourTable.jsx';
import TextEdit from './TextEdit.jsx';
import GdtDialog from './GdtDialog.jsx';
import { onSheet } from './gdt.js';
import {
  EMPTY_LAYOUT, layoutKey, loadLayout, sameLayout, saveLayout, textEdits,
} from './layout.js';
import { clearLast, forgetFile, keepFile, keptFile, loadGrid, loadLast, loadSettings, saveGrid, saveLast, saveSettings } from './session.js';
import { DEFAULT_GRID, SPACINGS } from './snap.js';
import { detailText } from './detail.js';
import { CrosshairIcon } from './icons.jsx';

const MODES = ['PROTO', 'NCT', 'CT'];

const ORIENTATIONS = [
  { value: 'auto', label: 'Auto (long side horizontal)' },
  { value: 'x', label: 'As modelled (X right)' },
  { value: 'y', label: 'Y horizontal' },
  { value: 'z', label: 'Z horizontal' },
  { value: 'auto180', label: 'Auto, turned 180°' },
  { value: 'x180', label: 'As modelled, turned 180°' },
  { value: 'y180', label: 'Y horizontal, turned 180°' },
  { value: 'z180', label: 'Z horizontal, turned 180°' },
];

const DATUMS = [
  { value: 'model', label: 'Model origin' },
  { value: 'corner', label: 'Mold corner (top right, bottom face)' },
  { value: 'custom', label: 'Custom per axis' },
];

// [axis, label, low end, high end] in drawing terms: x and y as seen in the top view, z the height.
const DATUM_AXES = [
  ['x', 'X datum (left to right)', 'Left edge', 'Right edge'],
  ['y', 'Y datum (front to back)', 'Front edge', 'Back edge'],
  ['z', 'Z datum (height)', 'Bottom face', 'Top face'],
];
const axisOptions = (low, high) => [
  { value: 'min', label: low },
  { value: 'max', label: high },
  { value: 'centre', label: 'Centre' },
  { value: 'origin', label: 'Model origin' },
  { value: 'offset', label: `Offset from ${low.toLowerCase()}` },
];

const ORIGINAL = 'original'; // the paint brush that gives a face its own colour back

// Title block fields always on show; the rest open with "All fields".
const TITLE_KEYS = ['tool_number', 'material'];

const META_FIELDS = [
  ['pos', 'POS'],
  ['description', 'Description'],
  ['quantity', 'Quantity'],
  ['material', 'Material'],
  ['heat', 'Heat treat.'],
  ['tool_number', 'Tool number'],
  ['tool_type', 'Tool type'],
  ['dl', 'D/L'],
  ['sheet_no', 'Sheet no.'],
  ['drawn_by', '3DR / Drawn'],
  ['drawn_2d', '2DR'],
  ['checked_by', 'Checked'],
  ['approved_by', 'Approved'],
  ['file_name', 'File name (default: uploaded file)'],
  ['date', 'Date'],
  ['company', 'Company'],
];

/** Page 1, route #/3d-to-2d: NX part or STEP → pick a part → 2D mold-detail sheet. */
export default function DrawingPage() {
  const [file, setFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [sid, setSid] = useState(null);
  const [components, setComponents] = useState([]);
  const [selected, setSelected] = useState(-1);
  const [mode, setMode] = useState('PROTO');
  const [orient, setOrient] = useState('auto');
  const [meta, setMeta] = useState({});
  const [showFields, setShowFields] = useState(false);
  const [query, setQuery] = useState('');
  const [svg, setSvg] = useState('');
  const [files, setFiles] = useState({});
  const [pdfWarning, setPdfWarning] = useState('');
  const [loadWarning, setLoadWarning] = useState(''); // what the NX reader could not take over
  const [hasNx, setHasNx] = useState(false); // the app's PC has NX: it makes the _dwg.prt itself
  const [nxBusy, setNxBusy] = useState(false);
  const [nxReport, setNxReport] = useState(null); // {report, check} of the last NX drawing
  const [error, setError] = useState('');
  const [note, setNote] = useState('Upload an NX .prt file to start.');
  const [timing, setTiming] = useState('');
  const [busy, setBusy] = useState(false);
  const [zoom, setZoom] = useState(100);
  const [hidden, setHidden] = useState(true);
  const [isolated, setIsolated] = useState(false);
  const [exploded, setExploded] = useState(false); // split view: parts spread apart in 3D
  const [datum, setDatum] = useState('model');
  const [datumAxes, setDatumAxes] = useState({ x: 'max', y: 'max', z: 'min' });
  const [datumOffset, setDatumOffset] = useState({ x: 0, y: 0, z: 0 });
  const [picking, setPicking] = useState(false);
  const [pickPoint, setPickPoint] = useState(null);   // model point of the last datum pick, shown as a dot in 3D
  const [pickLabel, setPickLabel] = useState('');
  const [wireCut, setWireCut] = useState(false);
  const [refOnly, setRefOnly] = useState(true); // only the measurements the reference drawings show, each once
  const [hideRepeats, setHideRepeats] = useState(false); // a level dimensioned in one view is left out of the others
  const [showColours, setShowColours] = useState(false);
  const [engrave, setEngrave] = useState(false);
  const [engraving, setEngraving] = useState({ height: 1, depth: 0.1, mirrored: false, cavities: '' });
  const setEng = (key) => (v) => setEngraving((e) => ({ ...e, [key]: v }));
  const [measuring, setMeasuring] = useState(false);
  const [dims, setDims] = useState([]); // custom point-to-point dimensions {a, b} on the selected part, model mm
  const [pending, setPending] = useState(null); // first point of the dimension being measured
  const [painting, setPainting] = useState(false);
  const [brush, setBrush] = useState(null); // the colour key put on clicked faces; ORIGINAL takes the paint off
  const [paints, setPaints] = useState({}); // colours put on faces by hand: { part index: { face index: colour key } }
  const [paintUndo, setPaintUndo] = useState([]); // paints before each click
  const [colours, setColours] = useState([]); // the colour table, for the brush and the 3D view
  const [fileHash, setFileHash] = useState(''); // the STEP file's content hash: saved layouts are keyed by it
  const [layout, setLayout] = useState(EMPTY_LAYOUT); // text edits and label moves of the sheet on show (layout.js)
  const [editing, setEditing] = useState(null);
  const [editMode, setEditMode] = useState(false); // the 2D toolbar's Edit button: texts on the sheet are clickable
  const [gdtEdit, setGdtEdit] = useState(null); // the GD&T dialog: null closed, 'new', or the index of a placed one
  const [placing, setPlacing] = useState(null); // GD&T being placed by clicks: { entry, leader, index, to }
  const [grid, setGrid] = useState(() => {
    const g = loadGrid() || {};
    return {
      show: typeof g.show === 'boolean' ? g.show : DEFAULT_GRID.show,
      snap: typeof g.snap === 'boolean' ? g.snap : DEFAULT_GRID.snap,
      spacing: SPACINGS.includes(g.spacing) ? g.spacing : DEFAULT_GRID.spacing,
    };
  }); // grid & snap in the 2D preview (snap.js), the same for every sheet
  const setGridKey = (k) => (v) => setGrid((g) => ({ ...g, [k]: v }));
  useEffect(() => saveGrid(grid), [grid]);
  const nTexts = Object.keys(layout.texts).length;
  const nMoves = Object.keys(layout.moves).length;
  // Refs: what async work (queued redraws) must read as it is now, not as it was when it started.
  const layoutRef = useRef(EMPTY_LAYOUT);
  const drawnRef = useRef(EMPTY_LAYOUT); // the layout the server last drew: a change it refuses goes back to this
  const shownRef = useRef(null); // { key, comp, opts } of the sheet on show: hand changes apply to it, whatever the settings say now
  const busyRef = useRef(false);
  const queuedRef = useRef(false); // a change came in while the sheet was being drawn: draw again with the newest layout
  const fileRef = useRef(null); // the STEP file, to send again when the server has forgotten it (restart)
  const sidRef = useRef(null);
  const restoreRef = useRef(false); // after a refresh: draw the restored part's sheet once it is loaded
  const showLayout = (l) => {
    layoutRef.current = l;
    setLayout(l);
  };
  const clearDims = () => {
    shownRef.current = null;
    showLayout(EMPTY_LAYOUT); // a layout belongs to one part; its saved copy comes back at the next Generate
    setPlacing(null);
    setGdtEdit(null);
    setDims([]);
    setPending(null);
    setMeasuring(false);
  };

  function addPoint(p) {
    if (!pending) return setPending(p);
    if (Math.hypot(p[0] - pending[0], p[1] - pending[1], p[2] - pending[2]) < 1e-3) return; // same point twice
    setDims((d) => [...d, { a: pending, b: p }]);
    setPending(null);
  }

  async function loadColours() {
    try {
      const res = await fetch('/api/colours');
      if (res.ok) setColours((await res.json()).colours);
    } catch {
      // the server is not up: the next change or refresh tries again
    }
  }
  useEffect(() => {
    loadColours();
  }, []);
  const rgbOf = useMemo(() => Object.fromEntries(colours.map((c) => [c.key, c.rgb])), [colours]);
  const paintRgb = useMemo(
    () => components.map((_, i) => Object.fromEntries(Object.entries(paints[i] || {}).map(([f, k]) => [f, rgbOf[k]]))),
    [components, paints, rgbOf],
  );
  const nPainted = Object.keys(paints[selected] || {}).length;

  // New paint: the sheet on show takes it at once, with its own settings and hand edits (the server skips an edit whose text changed).
  function applyPaints(next) {
    setPaints(next);
    const t = shownRef.current;
    if (!t || t.comp !== selected) {
      setNote('Press Generate 2D drawing to use the painted colours on the sheet.');
      return;
    }
    const on = next[selected] || {};
    const { paint: _, ...rest } = t.opts;
    const opts = Object.keys(on).length ? { ...rest, paint: on } : rest;
    shownRef.current = { ...t, opts, key: layoutKey(fileHash, t.comp, opts) };
    commitLayout(layoutRef.current);
    redraw();
  }
  function setPartPaint(part) {
    setPaintUndo((u) => [...u, paints]);
    applyPaints({ ...paints, [selected]: part });
  }
  function paintFace(face) {
    const part = { ...paints[selected] };
    if ((brush === ORIGINAL ? undefined : brush) === part[face]) return;
    if (brush === ORIGINAL) delete part[face];
    else part[face] = brush;
    setPartPaint(part);
  }

  // The colour table changed: the server reads the open file again, so faces with that NX number change in 3D too.
  async function coloursChanged() {
    loadColours();
    const f = fileRef.current;
    if (!f) return;
    try {
      const body = await uploadStep(f);
      if (fileRef.current !== f) return; // another file was opened meanwhile
      sidRef.current = body.sid;
      setSid(body.sid);
      setComponents(body.components || []);
      setLoadWarning((body.warnings || []).join(' '));
      redraw(); // the sheet on show takes the new tolerances at once
    } catch (e) {
      setError(`The 3D view still shows the old colours: ${e.message || e}`);
    }
  }

  const viewerRef = useRef(null);
  const sheetRef = useRef(null);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return components.map((c, i) => ({ ...c, i })).filter((c) => !q || c.name?.toLowerCase().includes(q));
  }, [components, query]);

  async function uploadStep(f) {
    const fd = new FormData();
    fd.append('file', f);
    const res = await fetch('/api/upload', { method: 'POST', body: fd });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(detailText(body.detail) || 'Upload failed.');
    return body;
  }

  // Settings saved for a STEP file come back when it is opened again (or restored after a refresh).
  function applySettings(st, n) {
    const has = (k, t) => typeof st[k] === t;
    if (MODES.includes(st.mode)) setMode(st.mode);
    if (ORIENTATIONS.some((o) => o.value === st.orient)) setOrient(st.orient);
    if (has('hidden', 'boolean')) setHidden(st.hidden);
    if (DATUMS.some((o) => o.value === st.datum)) setDatum(st.datum);
    if (has('datumAxes', 'object') && st.datumAxes) setDatumAxes((d) => ({ ...d, ...st.datumAxes }));
    if (has('datumOffset', 'object') && st.datumOffset) setDatumOffset((d) => ({ ...d, ...st.datumOffset }));
    if (has('wireCut', 'boolean')) setWireCut(st.wireCut);
    setRefOnly(st.refOnly !== false);
    if (has('hideRepeats', 'boolean')) setHideRepeats(st.hideRepeats);
    if (has('engrave', 'boolean')) setEngrave(st.engrave);
    if (has('engraving', 'object') && st.engraving) setEngraving((e) => ({ ...e, ...st.engraving }));
    if (has('meta', 'object') && st.meta) setMeta(st.meta);
    const part = Number.isInteger(st.selected) && st.selected < n ? st.selected : n === 1 ? 0 : -1;
    setSelected(part);
    setDims(part === st.selected && Array.isArray(st.dims) ? st.dims : []);
    if (has('paints', 'object') && st.paints) setPaints(st.paints);
  }

  async function onFile(next, restored = false) {
    setLoadWarning('');
    setNxReport(null);
    setFileHash(''); // first, so the autosave does not write this file's reset onto the last file's settings
    setPaints({});
    setPaintUndo([]);
    setPainting(false);
    if (!next) {
      clearLast(); // removed on purpose: nothing to restore
      forgetFile();
      fileRef.current = null;
      setFile(null);
      setSid(null);
      setComponents([]);
      setSelected(-1);
      setSvg('');
      setFiles({});
      setTiming('');
      setIsolated(false);
      setExploded(false);
      clearDims();
      setNote('Upload an NX .prt file to start.');
      return;
    }
    setFile(next);
    setError('');
    setPdfWarning('');
    setSvg('');
    setFiles({});
    setComponents([]);
    setSid(null);
    setSelected(-1);
    clearDims();
    if (!/\.(stp|step|prt|zip)$/i.test(next.name)) {
      setError('Choose a .stp, .step or .prt file, or a .zip of .prt files.');
      return;
    }
    setUploading(true);
    setNote(`Parsing ${next.name} (${(next.size / 1048576).toFixed(1)} MB). Large parts take a few seconds the first time.`);
    const t0 = performance.now();
    try {
      const body = await uploadStep(next);
      const list = body.components || [];
      const saved = body.hash ? loadSettings(body.hash) : null;
      fileRef.current = next;
      sidRef.current = body.sid;
      setSid(body.sid);
      setFileHash(body.hash || '');
      setComponents(list);
      setLoadWarning((body.warnings || []).join(' '));
      setHasNx(!!body.nx);
      if (saved) applySettings(saved, list.length);
      else setSelected(list.length === 1 || /\.prt$/i.test(next.name) ? 0 : -1); // a .prt lists its main body first
      if (body.hash) keepFile(body.hash, next); // for recovery after a refresh; refused quietly when the browser has no room
      setNote(restored
        ? `Restored ${next.name} from your last session: settings and sheet edits are back.`
        : `${list.length} component(s). ${saved ? 'Your saved settings for this file are back. ' : ''}Click a part in 3D or in the list.`);
      setTiming(`loaded in ${((performance.now() - t0) / 1000).toFixed(1)} s`);
    } catch (e) {
      restoreRef.current = false;
      setError(e.message || String(e));
      setNote('Upload failed.');
    } finally {
      setUploading(false);
    }
  }

  // Snap a point clicked in 3D to a hole centre or face level; the axes it fixes become offsets, the others stay.
  async function snapDatum(point, o = orient) {
    try {
      const res = await fetch('/api/datum_pick', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sid, comp: selected, orient: o, point }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(detailText(body.detail) || 'Could not set the datum there.');
        return;
      }
      const fixed = DATUM_AXES.map(([a]) => a).filter((a) => body[a] != null);
      setDatum('custom');
      setDatumAxes((d) => ({ ...d, ...Object.fromEntries(fixed.map((a) => [a, 'offset'])) }));
      setDatumOffset((d) => ({ ...d, ...Object.fromEntries(fixed.map((a) => [a, body[a]])) }));
      setPickPoint(point);
      setPickLabel(body.label);
      setPicking(false);
      setError('');
      setNote(`Datum on ${body.label}. Axes it does not fix keep their setting.`);
    } catch {
      setError('Could not reach the server to set the datum.');
    }
  }

  function pick(index) {
    if (index !== selected) {
      setIsolated(false);
      setPicking(false);
      setPainting(false);
      setPickPoint(null);
      setPickLabel('');
      clearDims(); // the points belong to one part
    }
    setSelected(index);
    setNxReport(null);
    setSvg('');
    setFiles({});
    setPdfWarning('');
  }

  // Text edit from the Edit button's dialog: the label keeps its position.
  function saveText(e) {
    const l = layoutRef.current;
    const texts = { ...l.texts };
    if (e.text === e.was) delete texts[e.i];
    else texts[e.i] = { was: e.was, text: e.text };
    setEditing(null);
    change({ ...l, texts });
  }

  // A label dragged (or moved with the arrow keys): every text of it moves by the same step, its value stays.
  function moveLabel(items, dx, dy) {
    const l = layoutRef.current;
    const g = items.find((it) => it.tag?.k === 'gdt'); // a GD&T frame or datum symbol: its place moves, the leader tip stays
    if (g) {
      const gdt = l.gdt.map((x, n) => (n === g.tag.n ? { ...x, at: onSheet([x.at[0] + dx, x.at[1] + dy]) } : x));
      return change({ ...l, gdt });
    }
    const to = (v) => Math.round(Math.max(-300, Math.min(300, v)) * 100) / 100; // 0.01 mm (keeps a snapped label on the grid), inside the API's range
    const moves = { ...l.moves };
    for (const { i, shown } of items) {
      const m = moves[i] || { was: l.texts[i]?.was ?? shown, dx: 0, dy: 0 };
      moves[i] = { ...m, dx: to(m.dx + dx), dy: to(m.dy + dy) };
      if (!moves[i].dx && !moves[i].dy) delete moves[i];
    }
    change({ ...l, moves });
  }

  // GD&T, as in SolidWorks: the dialog fills it in, then clicks on the sheet place it (leader tip first, then the frame).
  function placeGdt(entry, leader, index) {
    setGdtEdit(null);
    setPlacing({ entry, leader, index, to: null });
  }
  function placeAt(p) {
    const pl = placing;
    if (!pl) return;
    if (pl.leader && !pl.to) return setPlacing({ ...pl, to: onSheet(p) });
    const l = layoutRef.current;
    const item = { ...pl.entry, at: onSheet(p), ...(pl.to ? { to: pl.to } : {}) };
    setPlacing(null);
    change({ ...l, gdt: pl.index == null ? [...l.gdt, item] : l.gdt.map((x, n) => (n === pl.index ? item : x)) });
  }
  function saveGdt(index, item) {
    const l = layoutRef.current;
    setGdtEdit(null);
    change({ ...l, gdt: l.gdt.map((x, n) => (n === index ? item : x)) });
  }
  function deleteGdt(index) {
    const l = layoutRef.current;
    setGdtEdit(null);
    change({ ...l, gdt: l.gdt.filter((_, n) => n !== index) });
  }
  useEffect(() => {
    if (!placing) return;
    const esc = (e) => e.key === 'Escape' && setPlacing(null);
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, [placing]);

  // Layout of the sheet on show, saved at once (before the redraw), so a refresh or crash keeps it.
  function commitLayout(l) {
    showLayout(l);
    const t = shownRef.current;
    if (t?.saved) saveLayout(t.key, l);
  }

  // Every hand change to the sheet: saved now, drawn as soon as the server is free.
  function change(next) {
    if (!shownRef.current || sameLayout(layoutRef.current, next)) return;
    commitLayout(next);
    redraw();
  }
  // The settings that change where texts sit on the sheet. Title-block fields do not (the sheet keeps room for the
  // most revision and tolerance rows, so their count shifts no text), so they stay out of the key.
  const sheetOpts = () => ({
    mode, orient, hidden, wire_cut: wireCut, custom_dims: dims,
    datum: datum === 'custom'
      ? Object.fromEntries(DATUM_AXES.map(([a]) => [a, datumAxes[a] === 'offset' ? Number(datumOffset[a]) || 0 : datumAxes[a]]))
      : datum,
    engraving: engrave
      ? { ...engraving, cavities: engraving.cavities.toUpperCase().split(/[\s,]+/).filter(Boolean) }
      : null,
    reference: refOnly,
    repeats: hideRepeats && !refOnly ? false : undefined, // left out when off, like paint
    paint: nPainted ? paints[selected] : undefined, // left out when there is none: layouts saved before painting keep their key
  });

  // POST /api/drawing. When the server answers "unknown model" (it restarted and lost the upload), the kept
  // STEP file is sent again and the request repeated once: the part indexes are the same for the same file.
  async function request(target, l) {
    const send = () => fetch('/api/drawing', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sid: sidRef.current, comp: target.comp, meta, ...target.opts, text_edits: textEdits(l), gdt: l.gdt || [] }),
    });
    let res = await send();
    if (res.status === 404 && fileRef.current) {
      const body = await res.clone().json().catch(() => ({}));
      if (body.detail === 'unknown model') {
        setNote('The server restarted: sending the file again…');
        const up = await uploadStep(fileRef.current);
        sidRef.current = up.sid;
        setSid(up.sid);
        res = await send();
      }
    }
    return { res, body: await res.json().catch(() => ({})) };
  }

  // PRT: NX on the app's PC draws the sheet on show, edits and all, then the browser saves the file.
  // Without NX there, a package to run on another PC is downloaded instead.
  async function savePrt() {
    const save = (url) => {
      const a = document.createElement('a');
      a.href = url;
      a.download = '';
      a.click();
    };
    if (!hasNx) {
      save(files.prt.replace('/nx-prt/', '/nx-package/'));
      setNote('No NX on this PC: extract the package on a PC with NX and run MAKE_DRAWING.cmd.');
      return;
    }
    setNxBusy(true);
    setError('');
    setNxReport(null);
    setNote('NX is making the PRT: this can take a few minutes. It downloads by itself when it is ready.');
    try {
      const res = await fetch(files.prt, { method: 'POST' });
      const body = await res.json().catch(() => ({}));
      if (res.status === 404) throw new Error('The server has restarted: press Generate 2D drawing, then PRT again.');
      if (!res.ok) throw new Error(detailText(body.detail) || 'NX made no drawing.');
      save(body.file);
      setNxReport(body);
      setNote('The PRT is in your downloads, with the sheet as it was when you pressed the button.');
    } catch (e) {
      setError(e.message || String(e));
      setNote('NX made no drawing.');
    } finally {
      setNxBusy(false);
    }
  }

  // Draw target with layout l: 'ok', 'refused' (the server rejected the request: 4xx) or 'failed' (no answer, 5xx).
  async function draw(target, l, onOk) {
    busyRef.current = true;
    setBusy(true);
    setError('');
    setPdfWarning('');
    const t0 = performance.now();
    try {
      const { res, body } = await request(target, l);
      if (!res.ok) {
        setError(detailText(body.detail) || 'Drawing failed.');
        return res.status < 500 ? 'refused' : 'failed';
      }
      setSvg(body.svg || '');
      setNxReport(null); // it was about the sheet before
      setFiles(body.files || {});
      onOk?.();
      setPdfWarning(body.pdf_error || '');
      setNote((!target.opts.reference ? 'Drawing ready. ' : body.reference
        ? `Drawing ready, with the measurements of reference ${body.reference}. `
        : 'Drawing ready. No reference drawing fits this part (or a view or datum was set by hand): every level is dimensioned once. ') + 'Scroll to zoom; press Edit to move labels or change their text. Changes save automatically.');
      setTiming(`drawing in ${((performance.now() - t0) / 1000).toFixed(1)} s`);
      return 'ok';
    } catch (e) {
      setError(`${e.message || e}. Your changes are saved in this browser; press Generate 2D drawing to try again.`);
      return 'failed';
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  // Redraw the sheet on show with the newest layout; changes made meanwhile are drawn together right after.
  async function redraw() {
    const target = shownRef.current;
    if (!target) return;
    if (busyRef.current) {
      queuedRef.current = true;
      return;
    }
    queuedRef.current = false;
    const l = layoutRef.current;
    const result = await draw(target, l, () => (drawnRef.current = l));
    if (result === 'refused' && shownRef.current === target && !sameLayout(l, drawnRef.current)) {
      // the server would not take the change: go back to the layout it last drew (still on show) and save that
      commitLayout(drawnRef.current);
      setError((e) => `${e} That change was not applied.`);
      queuedRef.current = false;
    }
    if (queuedRef.current && shownRef.current) redraw();
  }

  // Generate 2D drawing: the saved layout for this file, part and settings comes back with it.
  async function generate() {
    if (selected < 0 || busyRef.current) return;
    const opts = sheetOpts();
    const target = { key: layoutKey(fileHash, selected, opts), comp: selected, opts, saved: !!fileHash };
    const l = target.saved ? loadLayout(target.key) : EMPTY_LAYOUT;
    const result = await draw(target, l, () => {
      shownRef.current = target;
      drawnRef.current = l;
      showLayout(l);
    });
    if (queuedRef.current) redraw();
    return result;
  }

  // Autosave: settings per STEP file, and which file and part are open (for recovery after a refresh).
  useEffect(() => {
    if (fileHash) saveSettings(fileHash, { mode, orient, hidden, datum, datumAxes, datumOffset, wireCut, engrave, engraving, meta, dims, selected, paints, hideRepeats, refOnly });
  }, [fileHash, mode, orient, hidden, datum, datumAxes, datumOffset, wireCut, engrave, engraving, meta, dims, selected, paints, hideRepeats, refOnly]);
  useEffect(() => {
    if (fileHash && file) saveLast({ hash: fileHash, name: file.name, drawn: !!svg || restoreRef.current });
  }, [fileHash, file, svg]);

  // After a refresh, a closed tab or a crash: open the last STEP file again (kept in this browser) and redraw its sheet.
  useEffect(() => {
    const last = loadLast();
    if (!last?.hash) return;
    keptFile(last.hash).then((f) => {
      if (!f) {
        setNote(`Last session: ${last.name}. Upload it again to continue; its settings and sheet edits are kept.`);
        return;
      }
      restoreRef.current = !!last.drawn;
      onFile(f, true);
    });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps -- once, on load
  useEffect(() => {
    if (restoreRef.current && sid && selected >= 0) {
      restoreRef.current = false;
      generate().then((r) => r === 'ok' && setNote(`Restored ${file?.name || 'your file'} from your last session: settings and sheet edits are back.`));
    }
  }, [sid, selected]); // eslint-disable-line react-hooks/exhaustive-deps -- runs generate with the restored settings

  const selectedName = selected >= 0 ? components[selected]?.name : null;
  const meta1 = META_FIELDS.filter(([k]) => TITLE_KEYS.includes(k));
  const metaRest = META_FIELDS.filter(([k]) => !TITLE_KEYS.includes(k));
  const metaInput = ([key, label]) => (
    <TextInput key={key} label={label} size="sm" value={meta[key] || ''} onChange={(v) => setMeta((m) => ({ ...m, [key]: v }))} />
  );

  return (
      <Stack className="page" width="100%" gap={0}>
        <TopNav
          label="3D to 2D Drawing"
          heading={<Heading level={1}>3D to 2D Drawing</Heading>}
          startContent={<Text type="supporting">NX part to colour-toleranced mold drawing, no NX needed</Text>}
          endContent={
            <HStack gap={2} align="center">
              {['svg', 'dxf', 'pdf'].map((kind) =>
                files[kind] ? <Button key={kind} size="sm" variant="ghost" label={kind.toUpperCase()} tooltip={`Download ${kind.toUpperCase()}`} href={files[kind]} /> : null,
              )}
              {files.prt && (
                <Button size="sm" variant="ghost" label="PRT" tooltip={hasNx ? 'NX makes this sheet as a _dwg.prt, then it downloads. With an NX part, its dimensions are real and linked to that part: both come in one ZIP' : 'Download a package to run on a PC with NX'} isDisabled={busy || nxBusy} isLoading={nxBusy} onClick={savePrt} />
              )}
              <Button size="sm" variant="secondary" label="Colour tolerances" onClick={() => setShowColours(true)} />
              <Button
                size="sm"
                variant="primary"
                label="Generate 2D drawing"
                isDisabled={selected < 0 || busy || uploading}
                isLoading={busy}
                onClick={() => generate()}
              />
            </HStack>
          }
        />
        <ColourTable isOpen={showColours} onOpenChange={setShowColours} onChanged={coloursChanged} />

        <HStack as="section" aria-label="Drawing setup" className="ribbon" gap={0} width="100%">
          <VStack className="step" gap={2}>
            <Stack className="eyebrow"><Text type="supporting" weight="semibold">1 · NX part or STEP</Text></Stack>
            <HStack gap={2} align="center" width="100%">
              <FileInput
                label="NX part or STEP file"
                isLabelHidden
                accept=".stp,.step,.prt,.zip"
                value={file}
                onChange={onFile}
                isLoading={uploading}
                isDisabled={uploading}
                placeholder="Choose a .prt, a .zip of parts, or a STEP file"
                width="100%"
              />
            </HStack>
            <Text type="supporting" maxLines={1}>{note}{timing && ` (${timing})`}</Text>
          </VStack>

          <VStack className="step" gap={2}>
            <Stack className="eyebrow"><Text type="supporting" weight="semibold">2 · Tolerance mode</Text></Stack>
            <HStack gap={3} align="end" width="100%">
              <Stack className="fixed" padding={0}>
                <SegmentedControl label="Tolerance mode" value={mode} onChange={setMode} size="sm" isDisabled={busy}>
                  {MODES.map((m) => (
                    <SegmentedControlItem key={m} value={m} label={m} />
                  ))}
                </SegmentedControl>
              </Stack>
              <Selector
                label="Orientation"
                isLabelHidden
                value={orient}
                onChange={(v) => {
                  setOrient(v || 'auto');
                  if (pickPoint) snapDatum(pickPoint, v || 'auto');   // offsets are along the drawing axes, which follow the orientation
                }}
                options={ORIENTATIONS}
                isDisabled={busy}
                size="sm"
                width="100%"
              />
            </HStack>
            <Text type="supporting">
              Auto puts the longest side horizontal.
            </Text>
          </VStack>

          <VStack className="step" gap={2}>
            <Stack className="eyebrow"><Text type="supporting" weight="semibold">3 · Datum 0.000 &amp; sheet</Text></Stack>
            <HStack gap={2} align="center" width="100%">
              <Selector
                label="Datum 0.000"
                isLabelHidden
                value={datum}
                onChange={(v) => setDatum(v || 'model')}
                options={DATUMS}
                isDisabled={busy}
                size="sm"
                width="100%"
              />
              <Stack className="fixed" padding={0}>
                <Button
                  label={picking ? 'Cancel pick' : 'Pick in 3D'}
                  icon={<Icon icon={CrosshairIcon} size="sm" color="accent" />}
                  variant="secondary"
                  size="sm"
                  isDisabled={selected < 0 || busy}
                  onClick={() => {
                    setPicking((v) => !v);
                    setMeasuring(false);
                    setPainting(false);
                  }}
                />
              </Stack>
            </HStack>
            <HStack gap={4} align="center" width="100%">
              <CheckboxInput label="Wire-cut" value={wireCut} onChange={setWireCut} isDisabled={busy} size="sm" />
              <CheckboxInput label="Hidden lines" value={hidden} onChange={setHidden} isDisabled={busy} size="sm" />
              <CheckboxInput label="Reference dimensions" value={refOnly} onChange={setRefOnly} isDisabled={busy} size="sm" />
              <CheckboxInput label="Hide repeats" value={hideRepeats || refOnly} onChange={setHideRepeats} isDisabled={busy || refOnly} size="sm" />
              <CheckboxInput label="Engraving" value={engrave} onChange={setEngrave} isDisabled={busy} size="sm" />
            </HStack>
          </VStack>
        </HStack>

        {error && (
          <Stack padding={2} width="100%">
            <Banner status="error" title="Something went wrong" description={error} isDismissable onDismiss={() => setError('')} />
          </Stack>
        )}

        <HStack as="main" className="workspace" gap={0} width="100%">
          <Stack as="aside" className="index" isScrollable padding={4} gap={3}>
            <HStack gap={2} align="center" hAlign="between" width="100%">
              <Heading level={2}>Parts index</Heading>
              <Text type="code" color="secondary" hasTabularNumbers>{shown.length} / {components.length}</Text>
            </HStack>
            <TextInput label="Search parts" isLabelHidden placeholder="Search by name" value={query} onChange={setQuery} hasClear size="sm" />
            <Stack className="part-list" gap={0.5} padding={0} width="100%">
              {shown.map((c) => (
                <Item
                  key={c.i}
                  label={<Text type="code">{c.name || `Component ${c.i}`}</Text>}
                  labelLines={1}
                  density="compact"
                  isSelected={c.i === selected}
                  onClick={() => pick(c.i)}
                />
              ))}
              {!shown.length && (
                <Text type="supporting">{components.length ? 'No part matches.' : 'Parts appear here after you load a file.'}</Text>
              )}
            </Stack>

            {datum === 'custom' && (
              <VStack className="index-section" gap={2} width="100%">
                <Stack className="eyebrow"><Text type="supporting" weight="semibold">Datum per axis</Text></Stack>
                {picking && <Text type="supporting">Click a hole or a flat face on the selected part.</Text>}
                {!picking && pickLabel && <Text type="supporting">Picked: {pickLabel}</Text>}
                {DATUM_AXES.map(([a, label, low, high]) => (
                  <VStack key={a} gap={1} width="100%">
                    <Selector
                      label={label}
                      value={datumAxes[a]}
                      onChange={(v) => {
                        setDatumAxes((d) => ({ ...d, [a]: v || 'min' }));
                        setPickPoint(null);   // edited by hand: the 3D dot no longer shows the datum
                        setPickLabel('');
                      }}
                      options={axisOptions(low, high)}
                      isDisabled={busy}
                      size="sm"
                    />
                    {datumAxes[a] === 'offset' && (
                      <NumberInput
                        label={`${a.toUpperCase()} offset from ${low.toLowerCase()} (mm)`}
                        size="sm"
                        min={0}
                        max={10000}
                        step={0.5}
                        value={datumOffset[a]}
                        onChange={(v) => {
                          setDatumOffset((d) => ({ ...d, [a]: v }));
                          setPickPoint(null);
                          setPickLabel('');
                        }}
                        isDisabled={busy}
                      />
                    )}
                  </VStack>
                ))}
              </VStack>
            )}

            {(measuring || dims.length > 0) && (
              <VStack className="index-section" gap={2} width="100%">
                <Stack className="eyebrow"><Text type="supporting" weight="semibold">Custom dimensions</Text></Stack>
                <Text type="supporting">On the sheet each one is flagged C1, C2 ... with its true 3D length.</Text>
                {dims.map((d, i) => (
                  <HStack key={i} gap={2} align="center" hAlign="between" width="100%">
                    <Text type="code" hasTabularNumbers>
                      C{i + 1} · {Math.hypot(d.b[0] - d.a[0], d.b[1] - d.a[1], d.b[2] - d.a[2]).toFixed(3)} mm
                    </Text>
                    <Button size="sm" variant="ghost" label="Remove" tooltip={`Remove C${i + 1}`} onClick={() => setDims((all) => all.filter((_, j) => j !== i))} />
                  </HStack>
                ))}
              </VStack>
            )}

            {engrave && (
              <VStack className="index-section" gap={2} width="100%">
                <Stack className="eyebrow"><Text type="supporting" weight="semibold">Engraving table</Text></Stack>
                <NumberInput label="Character height (mm)" size="sm" min={0.1} max={20} step={0.1} value={engraving.height} onChange={setEng('height')} />
                <NumberInput label="Depth (mm)" size="sm" min={0.01} max={5} step={0.01} value={engraving.depth} onChange={setEng('depth')} />
                <CheckboxInput label="Mirrored" value={engraving.mirrored} onChange={setEng('mirrored')} size="sm" />
                <TextInput
                  label="Cavity IDs"
                  description="Comma separated, ranges allowed: 1A-8A, 9B"
                  size="sm"
                  value={engraving.cavities}
                  onChange={setEng('cavities')}
                />
              </VStack>
            )}

            <VStack className="index-section title-block" gap={2} width="100%">
              <Stack className="eyebrow"><Text type="supporting" weight="semibold">Title block</Text></Stack>
              {meta1.map(metaInput)}
              {showFields && metaRest.map(metaInput)}
              <Button
                label={showFields ? 'Fewer fields' : `All fields (${META_FIELDS.length})`}
                variant="ghost"
                size="sm"
                width="100%"
                onClick={() => setShowFields((v) => !v)}
              />
            </VStack>
          </Stack>

          <Stack as="section" aria-label="3D preview" className="pane" gap={0} padding={0}>
            <Toolbar
              label="3D preview"
              size="sm"
              dividers={['bottom']}
              startContent={
                <HStack gap={2} align="center">
                  <Text type="label">3D preview</Text>
                  {selectedName && <Text type="code" color="secondary" maxLines={1}>{selectedName}</Text>}
                </HStack>
              }
              endContent={
                <HStack gap={1} align="center">
                  <Button size="sm" variant="secondary" label="Fit" isDisabled={!components.length} onClick={() => viewerRef.current?.fit()} />
                  <Button
                    size="sm"
                    variant="secondary"
                    label={isolated ? 'Show all' : 'Isolate part'}
                    isDisabled={selected < 0}
                    onClick={() => setIsolated((v) => !v)}
                  />
                  <Button
                    size="sm"
                    variant="secondary"
                    label={exploded ? 'Join' : 'Split'}
                    tooltip={exploded ? 'Put the parts back together' : 'Spread the assembly into its separate parts'}
                    isDisabled={components.length < 2}
                    onClick={() => setExploded((v) => !v)}
                  />
                  <Button
                    size="sm"
                    variant={measuring ? 'primary' : 'secondary'}
                    label={measuring ? 'Stop measuring' : 'Measure'}
                    tooltip="Click two points on the part for a custom dimension"
                    isDisabled={selected < 0 || dims.length >= 20}
                    onClick={() => {
                      setMeasuring((v) => !v);
                      setPending(null);
                      setPicking(false);
                      setPainting(false);
                    }}
                  />
                  <Button
                    size="sm"
                    variant={painting ? 'primary' : 'secondary'}
                    label={painting ? 'Done painting' : 'Paint faces'}
                    tooltip="Put a colour of the tolerance table on faces of the part"
                    isDisabled={selected < 0 || !colours.length}
                    onClick={() => {
                      if (!rgbOf[brush]) setBrush((colours.findLast((c) => !c.builtin) || colours[0]).key); // the colour added last
                      setPainting((v) => !v);
                      setMeasuring(false);
                      setPending(null);
                      setPicking(false);
                    }}
                  />
                  <Button size="sm" variant="ghost" label="Clear" tooltip="Clear selection" isDisabled={selected < 0} onClick={() => pick(-1)} />
                </HStack>
              }
            />
            {painting && (
              <HStack gap={2} padding={2} align="center" width="100%">
                <Stack className="swatch" role="img" aria-label="Colour to paint" style={{ backgroundColor: rgbOf[brush] ? `rgb(${rgbOf[brush].join(',')})` : 'transparent' }} />
                <Selector
                  label="Colour to paint"
                  isLabelHidden
                  size="sm"
                  width={260}
                  value={brush}
                  onChange={(v) => v && setBrush(v)}
                  options={[
                    ...colours.map((c) => ({ value: c.key, label: `${c.name} (${c.nx})` })).reverse(),
                    { value: ORIGINAL, label: 'Original colour (remove paint)' },
                  ]}
                />
                <Button
                  size="sm"
                  variant="ghost"
                  label="Undo"
                  isDisabled={!paintUndo.length}
                  onClick={() => {
                    applyPaints(paintUndo.at(-1));
                    setPaintUndo((u) => u.slice(0, -1));
                  }}
                />
                <Button size="sm" variant="ghost" label={`Remove all (${nPainted})`} isDisabled={!nPainted} onClick={() => setPartPaint({})} />
              </HStack>
            )}
            <Stack className="pane-body" padding={0} width="100%" height="100%">
              <Viewer
                components={components}
                selected={selected}
                isolated={isolated}
                exploded={exploded}
                onSelect={pick}
                apiRef={viewerRef}
                picking={picking || measuring || painting}
                onFace={painting ? paintFace : null}
                paint={paintRgb}
                onPick={measuring ? addPoint : snapDatum}
                snap={measuring}
                marks={dims}
                pending={pending}
                marker={datum === 'custom' ? pickPoint : null}
              />
              {!components.length && (
                <Stack className="empty">
                  <Text type="supporting">Load a file in step 1 to see the assembly.</Text>
                </Stack>
              )}
              {(measuring || picking || painting || (datum === 'custom' && pickLabel)) && (
                <HStack className="readout" gap={3} align="center">
                  <Text type="code" color="accent">
                    {painting
                      ? 'Paint · click a face; drag to turn the part'
                      : measuring
                      ? `C${dims.length + 1} · click the ${pending ? 'second' : 'first'} point (snaps to corners)`
                      : picking ? 'Click a hole or flat face' : `Datum 0.000 · ${pickLabel}`}
                  </Text>
                </HStack>
              )}
            </Stack>
          </Stack>

          <Stack as="section" aria-label="2D drawing" className="pane" gap={0} padding={0}>
            <Toolbar
              label="2D drawing"
              size="sm"
              dividers={['bottom']}
              startContent={
                <HStack gap={2} align="center">
                  <Text type="label">2D drawing</Text>
                  {svg && <Stack className="ready" padding={0}><Text type="code" color="inherit">Ready · {mode}</Text></Stack>}
                </HStack>
              }
              endContent={
                <HStack gap={1} align="center">
                  <Button
                    size="sm"
                    variant={editMode ? 'primary' : 'secondary'}
                    label={editMode ? 'Done editing' : 'Edit'}
                    aria-pressed={editMode}
                    isDisabled={!svg}
                    onClick={() => setEditMode((m) => !m)}
                  />
                  <Button
                    size="sm"
                    variant={gdtEdit != null || placing ? 'primary' : 'secondary'}
                    label={layout.gdt.length ? `GD&T (${layout.gdt.length})` : 'GD&T'}
                    tooltip="Add a geometric tolerance or datum feature symbol, as in SolidWorks"
                    isDisabled={!svg}
                    onClick={() => (placing ? setPlacing(null) : setGdtEdit('new'))}
                  />
                  <Button
                    size="sm"
                    variant={grid.show ? 'secondary' : 'ghost'}
                    label="Grid"
                    aria-pressed={grid.show}
                    isDisabled={!svg}
                    onClick={() => setGridKey('show')(!grid.show)}
                  />
                  <Button
                    size="sm"
                    variant={grid.snap ? 'secondary' : 'ghost'}
                    label={grid.snap ? 'Snap on' : 'Snap off'}
                    aria-pressed={grid.snap}
                    isDisabled={!svg}
                    onClick={() => setGridKey('snap')(!grid.snap)}
                  />
                  <Selector
                    label="Grid spacing"
                    isLabelHidden
                    size="sm"
                    width={92}
                    value={String(grid.spacing)}
                    onChange={(v) => setGridKey('spacing')(Number(v) || DEFAULT_GRID.spacing)}
                    options={SPACINGS.map((n) => ({ value: String(n), label: `${n} mm` }))}
                    isDisabled={!svg}
                  />
                  {nMoves > 0 && (
                    <Button size="sm" variant="ghost" label="Reset label positions" onClick={() => change({ ...layoutRef.current, moves: {} })} />
                  )}
                  {nTexts > 0 && (
                    <Button size="sm" variant="ghost" label={`Reset ${nTexts} text edit(s)`} onClick={() => change({ ...layoutRef.current, texts: {} })} />
                  )}
                  <Button size="sm" variant="secondary" label="Fit" isDisabled={!svg} onClick={() => sheetRef.current?.fit()} />
                  <Button size="sm" variant="ghost" label="Zoom out" isDisabled={!svg} onClick={() => sheetRef.current?.zoomOut()}>
                    −
                  </Button>
                  <Text type="code" hasTabularNumbers>{zoom}%</Text>
                  <Button size="sm" variant="ghost" label="Zoom in" isDisabled={!svg} onClick={() => sheetRef.current?.zoomIn()}>
                    +
                  </Button>
                </HStack>
              }
            />
            <Stack className="pane-body drafting-grid" padding={0} width="100%" height="100%">
              <SheetPreview
                svg={svg}
                apiRef={sheetRef}
                onZoom={setZoom}
                editable={editMode && !!svg}
                onEdit={(i, shown, tag) => (tag?.k === 'gdt'
                  ? setGdtEdit(tag.n)
                  : setEditing({ i, was: layout.texts[i]?.was ?? layout.moves[i]?.was ?? shown, text: shown }))}
                onMove={moveLabel}
                grid={grid}
                placing={!!placing && !!svg}
                onPlace={placeAt}
              />
              <TextEdit edit={editing} onSave={saveText} onClose={() => setEditing(null)} />
              <GdtDialog
                edit={gdtEdit}
                items={layout.gdt}
                onPlace={placeGdt}
                onSave={saveGdt}
                onDelete={deleteGdt}
                onEdit={setGdtEdit}
                onClose={() => setGdtEdit(null)}
              />
              {placing && svg && (
                <HStack className="readout" gap={3} align="center">
                  <Text type="code" color="accent">
                    {placing.leader && !placing.to
                      ? 'GD&T · click the feature the leader points at (an edge, a hole) · Esc cancels'
                      : 'GD&T · click where the frame goes (its lower-left corner) · Esc cancels'}
                  </Text>
                </HStack>
              )}
              {editMode && svg && !placing && (
                <HStack className="readout" gap={3} align="center">
                  <Text type="code" color="accent">
                    {busy
                      ? 'Updating the sheet… your change is already saved'
                      : `Edit mode · drag a label (its lines follow) or click a text to change it · ${grid.snap ? `snaps to the ${grid.spacing} mm grid and nearby labels (Alt: free)` : 'snap off'} · saved automatically`}
                  </Text>
                </HStack>
              )}
              {!svg && (
                <VStack className="empty" gap={2} hAlign="center">
                  <Heading level={3}>{selectedName ? 'Drafting sheet ready' : 'No part selected'}</Heading>
                  <Text type="supporting" justify="center">
                    {selectedName
                      ? `Generate 2D drawing projects the third-angle views and colour tolerances for ${selectedName}.`
                      : 'Pick a part in the index or click it in 3D, then generate its drawing.'}
                  </Text>
                </VStack>
              )}
            </Stack>
            {loadWarning && (
              <Stack padding={2} width="100%">
                <Banner status="warning" title="Notes on this NX file" description={loadWarning} />
              </Stack>
            )}
            {nxReport && (
              <Stack padding={2} width="100%">
                <Banner status={nxReport.check ? 'warning' : 'info'} title={nxReport.check ? 'Check this NX drawing' : 'NX drawing made'} description={nxReport.report} />
              </Stack>
            )}
            {pdfWarning && (
              <Stack padding={2} width="100%">
                <Banner status="warning" title="PDF not written" description={pdfWarning} />
              </Stack>
            )}
          </Stack>
        </HStack>
      </Stack>
  );
}
