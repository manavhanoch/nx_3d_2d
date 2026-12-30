import { useEffect, useRef } from 'react';
import { Stack } from '@astryxdesign/core/Stack';
import { edgesOf, nextLine, snapMove } from './snap.js';

const NS = 'http://www.w3.org/2000/svg';
const SNAP_PX = 6; // an edge lines up with another label's when this close on screen

// A text the pointer or keyboard can take: any text, in edit mode only. Out of it the sheet only pans and zooms.
const grabbable = (target, editable) => (editable ? target.closest?.('text[data-i]') : null);
// What a text is (Sheet.tag on the server, e.g. {k: 'gdt', n}), {} when untagged.
const tagOf = (t) => {
  try {
    return JSON.parse(t.dataset.tag || '{}');
  } catch {
    return {};
  }
};

/** SVG sheet with pointer zoom and pan. The SVG is inserted as a string. While `editable`, click (or Enter on)
 *  a text to edit it: onEdit(i, text) with i = its data-i, the index Sheet.edit on the server uses. Also while
 *  `editable`, drag a text, or move a focused one with the arrow keys, to move it: a measurement label (data-g)
 *  moves as one, onMove([{i, shown}], dx, dy) in sheet mm for each of its texts; return false to refuse.
 *  The server redraws the lines that reach a moved label, so they catch up when the sheet comes back.
 *  grid = { show, snap, spacing }: a grid in sheet mm from the bottom-left corner (display only, never in the
 *  downloads); with snap, a dragged label lines up with nearby labels' edges or centres, else its anchor goes to a
 *  grid point, and the arrow keys step from grid line to grid line. Alt held: a free move.
 *  onEdit and onMove also get each text's tag (Sheet.tag: {k: 'gdt', n} for GD&T).
 *  placing: a click (not a drag) on the sheet gives onPlace([x, y]) in sheet mm, y up; labels do not move meanwhile. */
export default function SheetPreview({ svg, apiRef, onZoom, editable, onEdit, onMove, grid, placing, onPlace }) {
  const viewRef = useRef(null);
  const innerRef = useRef(null);
  const tf = useRef({ z: 1, tx: 0, ty: 0 });
  const base = useRef(0); // sheet width in px at 100 % (the pane width at the last fit)
  const lastPct = useRef(null);

  // Zoom sets the sheet's width, not a CSS scale: a scaled layer is a stretched bitmap and blurs,
  // while a wider SVG is drawn again as vectors, sharp at every zoom.
  const apply = () => {
    const inner = innerRef.current;
    if (!inner) return;
    const { z, tx, ty } = tf.current;
    inner.style.width = `${base.current * z}px`;
    inner.style.transform = `translate(${tx}px, ${ty}px)`;
    const pct = Math.round(z * 100);
    if (pct !== lastPct.current) onZoom?.((lastPct.current = pct)); // panning must not re-render the app
  };

  const fit = () => {
    const view = viewRef.current;
    const inner = innerRef.current;
    if (!view || !inner) return;
    base.current = view.clientWidth;
    tf.current = { z: 1, tx: 0, ty: 0 };
    apply();
    const h = inner.firstElementChild?.getBoundingClientRect().height || 0;
    tf.current.ty = Math.max(0, (view.clientHeight - h) / 2);
    apply();
  };

  const zoomBy = (factor) => {
    const view = viewRef.current;
    if (!view || !innerRef.current) return;
    const mx = view.clientWidth / 2;
    const my = view.clientHeight / 2;
    const cur = tf.current;
    const f = factor;
    tf.current = { z: cur.z * f, tx: mx - (mx - cur.tx) * f, ty: my - (my - cur.ty) * f };
    apply();
  };

  useEffect(() => {
    const inner = innerRef.current;
    if (!inner) return;
    const keep = svg && inner.innerHTML; // a re-render after an edit keeps the view where it was
    inner.innerHTML = svg || '';
    if (svg && !keep) fit();
  }, [svg]);

  // The grid: two patterns (every spacing, and every 5 spacings stronger), above the white paper and under the drawing.
  useEffect(() => {
    const s = innerRef.current?.querySelector('svg');
    if (!s) return;
    s.querySelector('#ds-grid')?.remove();
    if (!grid?.show) return;
    const { width: W, height: H } = s.viewBox.baseVal;
    const pat = (id, sp, cls) =>
      `<pattern id="${id}" width="${sp}" height="${sp}" y="${H % sp}" patternUnits="userSpaceOnUse">` +
      `<path class="${cls}" d="M ${sp} 0 L 0 0 0 ${sp}" fill="none" vector-effect="non-scaling-stroke"/></pattern>`;
    const g = document.createElementNS(NS, 'g');
    g.id = 'ds-grid';
    g.setAttribute('aria-hidden', 'true');
    g.setAttribute('pointer-events', 'none');
    g.innerHTML = `<defs>${pat('ds-grid-minor', grid.spacing, 'sheet-grid-minor')}${pat('ds-grid-major', grid.spacing * 5, 'sheet-grid-major')}</defs>` +
      `<rect width="${W}" height="${H}" fill="url(#ds-grid-minor)"/><rect width="${W}" height="${H}" fill="url(#ds-grid-major)"/>`;
    (s.querySelector('rect') || s.firstChild)?.after(g);
  }, [svg, grid?.show, grid?.spacing]);

  // Keyboard users reach the same things in edit mode: every text is a tab stop (Enter edits it, arrow keys move it).
  useEffect(() => {
    innerRef.current?.querySelectorAll('text[data-i]').forEach((t) => {
      if (!editable) return ['tabindex', 'role', 'aria-label'].forEach((a) => t.removeAttribute(a));
      t.setAttribute('tabindex', '0');
      t.setAttribute('role', 'button');
      t.setAttribute('aria-label', `Edit ${t.textContent}, or move it with the arrow keys`);
    });
    const f = focusRef.current; // the label moved last keeps the focus across the rebuild
    if (f != null) innerRef.current?.querySelector(`text[data-i="${f}"]`)?.focus({ preventScroll: true });
  }, [svg, editable]);

  const editRef = useRef(onEdit);
  editRef.current = onEdit;
  const moveRef = useRef(onMove);
  moveRef.current = onMove;
  const editableRef = useRef(editable && !placing);
  editableRef.current = editable && !placing; // while placing GD&T, a click is a place, not a text
  const placeRef = useRef(onPlace);
  placeRef.current = placing ? onPlace : null;
  const gridRef = useRef(grid);
  gridRef.current = grid;
  const focusRef = useRef(null);
  useEffect(() => {
    const inner = innerRef.current;
    if (!inner) return;
    // The parts of a label (value, tolerance stack, note) and their transforms before the move.
    const partsOf = (t) =>
      (t.dataset.g ? [...inner.querySelectorAll(`text[data-g="${t.dataset.g}"]`)] : [t]).map((p) => ({ t: p, tr: p.getAttribute('transform') || '' }));
    const shift = (parts, d) => parts.forEach((p) => p.t.setAttribute('transform', `translate(${d[0]} ${d[1]}) ${p.tr}`));
    const restore = (parts) => parts.forEach((p) => (p.tr ? p.t.setAttribute('transform', p.tr) : p.t.removeAttribute('transform')));
    const sheet = () => inner.querySelector('svg');
    const snapping = (e) => gridRef.current?.snap && !e.altKey;
    // A label's place: its value text's anchor, and the box round all its texts (rotation included), in SVG units.
    const anchorOf = (parts) => [Number(parts[0].t.getAttribute('x')), Number(parts[0].t.getAttribute('y'))];
    const boxOf = (els, inv = sheet().getScreenCTM().inverse()) => {
      const b = { l: Infinity, r: -Infinity, t: Infinity, b: -Infinity };
      for (const el of els) {
        const r = el.getBBox();
        const m = inv.multiply(el.getScreenCTM());
        for (const [x, y] of [[r.x, r.y], [r.x + r.width, r.y], [r.x, r.y + r.height], [r.x + r.width, r.y + r.height]]) {
          const q = new DOMPoint(x, y).matrixTransform(m);
          b.l = Math.min(b.l, q.x); b.r = Math.max(b.r, q.x); b.t = Math.min(b.t, q.y); b.b = Math.max(b.b, q.y);
        }
      }
      return b;
    };
    // Everything a drag needs to snap, measured once when it starts: every other label as a box (a few hundred: cheap).
    const snapInfo = (parts) => {
      const anchor = anchorOf(parts);
      const inv = sheet().getScreenCTM().inverse(); // one matrix for every box
      const own = new Set(parts.map((p) => p.t));
      const labels = new Map();
      for (const t of inner.querySelectorAll('text[data-i]')) {
        if (own.has(t)) continue;
        const k = t.dataset.g ? `g${t.dataset.g}` : `i${t.dataset.i}`;
        labels.set(k, [...(labels.get(k) || []), t]);
      }
      return { anchor, box: boxOf(parts.map((p) => p.t), inv), edges: edgesOf([...labels.values()].map((els) => boxOf(els, inv))), tol: SNAP_PX / sheet().getScreenCTM().a, H: sheet().viewBox.baseVal.height };
    };
    // Guide lines across the sheet where the label lines up with another one; the DOM is touched only when they change.
    let shownGuides = '';
    const guides = (gd = {}) => {
      const key = `${gd.x ?? ''},${gd.y ?? ''}`;
      if (key === shownGuides) return;
      shownGuides = key;
      const s = sheet();
      let g = s.querySelector('#ds-guides');
      if (!g) {
        g = document.createElementNS(NS, 'g');
        g.id = 'ds-guides';
        g.setAttribute('aria-hidden', 'true');
        g.setAttribute('pointer-events', 'none');
        s.append(g);
      }
      const { width: W, height: H } = s.viewBox.baseVal;
      g.innerHTML = (gd.x != null ? `<line class="snap-guide" x1="${gd.x}" x2="${gd.x}" y1="0" y2="${H}" vector-effect="non-scaling-stroke"/>` : '') +
        (gd.y != null ? `<line class="snap-guide" y1="${gd.y}" y2="${gd.y}" x1="0" x2="${W}" vector-effect="non-scaling-stroke"/>` : '');
    };
    // d in SVG units (y down) -> onMove(items, dx, dy) in sheet mm, y up. Only the position changes, never the text.
    const finish = (parts, d) => {
      if (Math.hypot(...d) < 0.3) return restore(parts);
      const items = parts.map((p) => ({ i: Number(p.t.dataset.i), shown: p.t.textContent, tag: tagOf(p.t) }));
      if (moveRef.current?.(items, d[0], -d[1]) === false) restore(parts); // refused
    };

    // Arrow keys: 0.5 mm a press (Shift: 5 mm), sent once the keys rest for 600 ms.
    let kb = null;
    const commitKb = () => {
      if (!kb) return;
      clearTimeout(kb.timer);
      const k = kb;
      kb = null;
      finish(k.parts, k.d);
    };
    const STEP = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
    const key = (e) => {
      const t = grabbable(e.target, editableRef.current);
      if (!t) return;
      if (e.key === 'Enter' && editableRef.current) {
        e.preventDefault();
        commitKb();
        return editRef.current?.(Number(t.dataset.i), t.textContent, tagOf(t));
      }
      const step = STEP[e.key];
      if (!step) return;
      e.preventDefault();
      if (kb && !kb.parts.some((p) => p.t === t)) commitKb();
      kb ||= { parts: partsOf(t), d: [0, 0] };
      if (snapping(e)) {
        // from grid line to grid line (Shift: five lines); the label's anchor lands on the grid
        const g = gridRef.current;
        kb.a ||= anchorOf(kb.parts);
        const H = sheet().viewBox.baseVal.height;
        const at = [kb.a[0] + kb.d[0], kb.a[1] + kb.d[1]];
        const n = e.shiftKey ? 5 : 1;
        if (step[0]) kb.d[0] = nextLine(at[0], step[0], g.spacing, 0, n) - kb.a[0];
        if (step[1]) kb.d[1] = nextLine(at[1], step[1], g.spacing, H, n) - kb.a[1];
      } else {
        const n = e.shiftKey ? 5 : 0.5;
        kb.d = [kb.d[0] + step[0] * n, kb.d[1] + step[1] * n];
      }
      shift(kb.parts, kb.d);
      focusRef.current = t.dataset.i;
      clearTimeout(kb.timer);
      kb.timer = setTimeout(commitKb, 600);
    };

    // Pointer: a drag moves the whole label, following the pointer; a click opens the text.
    // A pointer can fire several moves a frame: each only keeps its position, and one frame callback reads the
    // matrix once, snaps and writes the transform once (reads before writes, so no forced layout per event).
    let drag = null;
    const toSheet = ([x, y], m) => [m.a * x + m.c * y + m.e, m.b * x + m.d * y + m.f];
    const matrix = () => sheet().getScreenCTM().inverse(); // covers the pan/zoom transform
    const down = (e) => {
      const t = grabbable(e.target, editableRef.current);
      if (!t || e.button !== 0) return;
      commitKb();
      drag = { t, parts: partsOf(t), p0: toSheet([e.clientX, e.clientY], matrix()), at: null, alt: false, frame: 0, d: [0, 0], raw: [0, 0] };
      t.setPointerCapture(e.pointerId);
    };
    const frame = () => {
      if (!drag?.at) return;
      drag.frame = 0;
      const p = toSheet(drag.at, matrix()); // read once a frame: a wheel zoom mid-drag stays right
      drag.raw = [p[0] - drag.p0[0], p[1] - drag.p0[1]];
      drag.d = drag.raw;
      if (gridRef.current?.snap && !drag.alt && Math.hypot(...drag.raw) >= 0.3) { // a click's jitter never snaps
        drag.snap ||= snapInfo(drag.parts);
        const { anchor, box, edges, tol, H } = drag.snap;
        const r = snapMove({ anchor, box, d: drag.raw, edges, spacing: gridRef.current.spacing, grid: true, tol, height: H });
        drag.d = r.d;
        guides(r.guides);
      } else guides();
      shift(drag.parts, drag.d);
    };
    const move = (e) => {
      if (!drag) return;
      drag.at = [e.clientX, e.clientY];
      drag.alt = e.altKey;
      drag.frame ||= requestAnimationFrame(frame);
    };
    const up = () => {
      if (!drag) return;
      if (drag.frame) { cancelAnimationFrame(drag.frame); frame(); } // the drop lands where the pointer is
      const { t, parts, d, raw } = drag;
      drag = null;
      guides();
      if (Math.hypot(...raw) < 0.3) {
        restore(parts);
        return editRef.current?.(Number(t.dataset.i), t.textContent, tagOf(t));
      }
      focusRef.current = null;
      finish(parts, d);
    };
    // a nudge still waiting is sent, never dropped: when the page goes, and on a redraw
    window.addEventListener('pagehide', commitKb);
    inner.addEventListener('keydown', key);
    inner.addEventListener('focusout', commitKb);
    inner.addEventListener('pointerdown', down);
    inner.addEventListener('pointermove', move);
    inner.addEventListener('pointerup', up);
    inner.addEventListener('pointercancel', up);
    return () => {
      commitKb();
      if (drag?.frame) cancelAnimationFrame(drag.frame);
      window.removeEventListener('pagehide', commitKb);
      inner.removeEventListener('keydown', key);
      inner.removeEventListener('focusout', commitKb);
      inner.removeEventListener('pointerdown', down);
      inner.removeEventListener('pointermove', move);
      inner.removeEventListener('pointerup', up);
      inner.removeEventListener('pointercancel', up);
    };
  }, []);

  useEffect(() => {
    if (apiRef) apiRef.current = { fit, zoomIn: () => zoomBy(1.25), zoomOut: () => zoomBy(1 / 1.25) };
  });

  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;

    const onWheel = (e) => {
      if (!svg) return;
      e.preventDefault();
      const rect = view.getBoundingClientRect();
      const f = e.deltaY < 0 ? 1.2 : 1 / 1.2;
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const cur = tf.current;
      tf.current = {
        z: cur.z * f,
        tx: mx - (mx - cur.tx) * f,
        ty: my - (my - cur.ty) * f,
      };
      apply();
    };

    let drag = null;
    let press = null; // where the pointer went down: a press that barely moves is a click (a GD&T place)
    const onDown = (e) => {
      if (!svg || e.button !== 0 || grabbable(e.target, editableRef.current)) return; // a label takes its own drag
      press = [e.clientX, e.clientY];
      drag = [e.clientX - tf.current.tx, e.clientY - tf.current.ty];
      view.setPointerCapture(e.pointerId);
      view.classList.add('is-dragging');
    };
    const onMove = (e) => {
      if (!drag) return;
      tf.current = { ...tf.current, tx: e.clientX - drag[0], ty: e.clientY - drag[1] };
      apply();
    };
    const onUp = (e) => {
      drag = null;
      view.classList.remove('is-dragging');
      const p = press;
      press = null;
      const s = innerRef.current?.querySelector('svg');
      if (!p || !placeRef.current || !s || e.type !== 'pointerup' || Math.hypot(e.clientX - p[0], e.clientY - p[1]) > 4) return;
      const q = new DOMPoint(e.clientX, e.clientY).matrixTransform(s.getScreenCTM().inverse()); // SVG units = sheet mm, y down
      placeRef.current([q.x, s.viewBox.baseVal.height - q.y]);
    };

    view.addEventListener('wheel', onWheel, { passive: false });
    view.addEventListener('pointerdown', onDown);
    view.addEventListener('pointermove', onMove);
    view.addEventListener('pointerup', onUp);
    view.addEventListener('pointercancel', onUp);
    return () => {
      view.removeEventListener('wheel', onWheel);
      view.removeEventListener('pointerdown', onDown);
      view.removeEventListener('pointermove', onMove);
      view.removeEventListener('pointerup', onUp);
      view.removeEventListener('pointercancel', onUp);
    };
  }, [svg]);

  return (
    <Stack ref={viewRef} className={`sheet-viewport${placing ? ' is-placing' : editable ? ' is-editing' : ''}`} width="100%" height="100%">
      <Stack ref={innerRef} className="sheet-inner" />
    </Stack>
  );
}
