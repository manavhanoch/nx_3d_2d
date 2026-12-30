"""Metric-Mold-Design style 36x24in sheet: 3 views + iso, colour-driven tolerances, title block."""
import math, datetime, json, base64, re, zlib
from contextlib import contextmanager
import numpy as np
from html import escape
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.gp import gp_Ax2, gp_Pnt, gp_Dir
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.GeomAbs import GeomAbs_Plane, GeomAbs_Cylinder
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box
from OCP.GProp import GProp_GProps
from OCP.BRepGProp import BRepGProp
from reportlab.pdfbase.pdfmetrics import stringWidth
from cad import bbox
from features import holes, arcs, bevels, pockets, plane_faces, codes_of, MIN_FACE_AREA, _span
from tolerances import PALETTE, TIGHT, critical, tol_text, governing, hole_tol, limits

def _neg(v): return tuple(-i for i in v)
def basis(orient, bb):
    """(R, D, U) right-handed: R = sheet-horizontal, D = depth, U = sheet-vertical.
    orient: auto | x | y | z, with "180" on the end for the top view turned half a turn about U (R and D reversed)."""
    ex = (bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]); X, Y, Z = (1, 0, 0), (0, 1, 0), (0, 0, 1)
    turn = orient.endswith("180"); orient = orient.removesuffix("180")
    if orient == "auto": orient = ("x", "y", "z")[max(range(3), key=lambda i: ex[i])]
    R, D, U = {"y": (Y, _neg(X), Z), "z": (Z, Y, _neg(X))}.get(orient, (X, Y, Z))
    return (_neg(R), _neg(D), U) if turn else (R, D, U)
def extents(bb, B):
    cs = [(x, y, z) for x in (bb[0], bb[3]) for y in (bb[1], bb[4]) for z in (bb[2], bb[5])]
    return [min(_dot(c, b) for c in cs) for b in B], [max(_dot(c, b) for c in cs) for b in B]
SCALES = [100, 50, 20, 10, 8, 5, 4, 2, 1, .5, .4, .25, .2, .1, .05, .04, .02, .01]
W_SHEET, H_SHEET = 914.4, 609.6   # 36 x 24 in
LAYERS = ("HIDDEN", "HATCH", "VISIBLE", "DIM_WITNESS", "DIM", "CHAIN", "BORDER")
STY = {"VISIBLE": ((0, 0, 0), .5, None), "HIDDEN": ((.45, .45, .45), .25, (4, 2.4)), "HATCH": ((0, 0, 0), .18, None),
       "DIM": ((0, 0, 0), .25, None), "DIM_WITNESS": ((0, 0, 0), .13, None), "CHAIN": ((0, 0, 0), .35, (8, 1.5, 1.5, 1.5)), "BORDER": ((0, 0, 0), .8, None),
       "TEXT": ((0, 0, 0), 0, None)}
HATCH_PITCH = 1.6    # mm between 45° section hatch lines on the sheet

def hatch(segs, pitch):
    """45° hatch lines inside closed boundaries given as 2D segments [((x1, y1), (x2, y2))]; even-odd, so holes stay clear."""
    w = lambda p: (p[1] - p[0]) / math.sqrt(2); u = lambda p: (p[0] + p[1]) / math.sqrt(2)
    if not segs: return []
    ws = [w(p) for s in segs for p in s]; out = []
    c = math.floor(min(ws) / pitch) * pitch + pitch / 2
    while c < max(ws):
        us = sorted(u(a) + (u(b) - u(a)) * (c - w(a)) / (w(b) - w(a)) for a, b in segs if (w(a) <= c) != (w(b) <= c))
        for u0, u1 in zip(us[::2], us[1::2]):   # back from (u, w) to (x, y)
            out.append([((u0 - c) / math.sqrt(2), (u0 + c) / math.sqrt(2)), ((u1 - c) / math.sqrt(2), (u1 + c) / math.sqrt(2))])
        c += pitch
    return out

BAND = 30            # mm of sheet kept free on each outer view edge for ordinate labels
PITCH = 4.0          # mm between ordinate labels (2.5 mm text): 1.5 mm clear between rows
PITCH_STACKED = 5.8  # a stacked tolerance makes the label 4.3 mm thick: 1.5 mm clear between rows
MIN_ANGLE = 0.25     # degrees; flatter tilts are modelling noise, not a callout
MIN_ANGLE_AREA = 2.0 # mm²; smaller angled faces (tiny drafts) get no angle callout

def spread(ps, pitch, hi=math.inf):
    """1D label placement: labels at least `pitch` apart, each crowded run centred on its features;
    labels that would pass hi slide back below it, pushing the ones under them along."""
    runs = []
    start = lambda r: sum(r) / len(r) - (len(r) - 1) * pitch / 2
    for p in sorted(ps):
        runs.append([p])
        while len(runs) > 1 and start(runs[-2]) + len(runs[-2]) * pitch > start(runs[-1]):
            runs[-2:] = [runs[-2] + runs[-1]]
    out = [start(r) + k * pitch for r in runs for k in range(len(r))]
    for i in reversed(range(len(out))): out[i] = min(out[i], hi if i == len(out) - 1 else out[i + 1] - pitch)
    return out

def _norm(v): n = math.sqrt(sum(i*i for i in v)); return tuple(i / n for i in v)
def _cross(a, b): return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])
def _dot(a, b): return sum(i*j for i, j in zip(a, b))

def text_box(it):
    """(x0, y0, x1, y1) a "T" item covers: 0.62 h per character; 90° text runs up the sheet."""
    _, x, y, t, h, anc, rot = it; w = .62 * h * len(t); off = {"start": 0, "middle": w / 2, "end": w}[anc]
    return (x - h, y - off, x + .3 * h, y - off + w) if rot else (x - off, y - .3 * h, x - off + w, y + h)

def reach(geo, p, k, o, edge):
    """True position of an ordinate value: the view vertex at p along axis k (0 = x, 1 = y) that lies
    nearest the dimension edge (o = +1 top / right). (p, edge) when the view has no vertex there."""
    m = np.abs(geo[:, k] - p) < .06 if geo is not None and len(geo) else None
    if m is None or not m.any(): return p, edge
    q = geo[m][np.argmax(o * geo[m][:, 1 - k])]; return float(q[k]), float(q[1 - k])

XDATA_APP, PDF_KEY = "DRAWING_STUDIO", "drawing-studio-data:"   # where the exports carry the text tags (sheetdata.py)

# Drafting symbols a hand-edited text can hold (SolidWorks' Add Symbol): the PDF font (Helvetica) and CAD's default
# fonts lack them, so the PDF and DXF draw them as strokes, in units of the text height h from the baseline:
# char -> (advance, strokes). Ø ± ° × are in Helvetica and print as text. The SVG keeps the character (the browser
# has a font for it), and every export keeps the whole text, so sheetdata.py reads it back with its symbols.
def _sym_arc(cx, cy, r, a0, a1, n=12):
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * k / n)), cy + r * math.sin(math.radians(a0 + (a1 - a0) * k / n))) for k in range(n + 1)]
TEXT_SYMBOLS = {
    "⌴": (.95, [[(.1, .72), (.1, .05), (.8, .05), (.8, .72)]]),                       # counterbore / spotface
    "⌵": (1.25, [[(.08, .72), (.6, .05), (1.12, .72)]]),                              # countersink (90°)
    "↧": (.8, [[(.1, .72), (.7, .72)], [(.4, .72), (.4, .05)], [(.2, .3), (.4, .05), (.6, .3)]]),   # depth
    "□": (.85, [[(.08, 0), (.72, 0), (.72, .64), (.08, .64), (.08, 0)]]),            # square
    "⌒": (1.0, [_sym_arc(.5, .2, .42, 20, 160)]),                                     # arc length
    "℄": (1.0, [_sym_arc(.45, .36, .36, 50, 310), [(.45, .78), (.45, -.06), (.9, -.06)]]),   # centre line
}

def text_runs(t, h):
    """Text t (height h, Helvetica) cut where it holds a TEXT_SYMBOLS character: [(x, piece, strokes)], x from the
    text's start, strokes None for a piece of text; and the whole width."""
    out, x, buf, bx = [], 0.0, "", 0.0
    for ch in t:
        if ch in TEXT_SYMBOLS:
            if buf: out.append((bx, buf, None)); buf = ""
            adv, st = TEXT_SYMBOLS[ch]
            out.append((x, ch, [[(x + u * h, v * h) for u, v in line] for line in st])); x += adv * h
        else:
            if not buf: bx = x
            buf += ch; x += stringWidth(ch, "Helvetica", h)
    if buf: out.append((bx, buf, None))
    return out, x

def _has_symbol(t): return any(ch in TEXT_SYMBOLS for ch in t)

def dashes(pts, pattern):
    """Polyline pts cut into its dashes: pattern = (dash, gap, ...) in mm, running on over the vertices."""
    out, cur, k, left = [], [pts[0]], 0, pattern[0]
    for a, b in zip(pts, pts[1:]):
        L = math.dist(a, b); at = 0.0
        while L - at > left:
            at += left; p = (a[0] + (b[0] - a[0]) * at / L, a[1] + (b[1] - a[1]) * at / L)
            if k % 2 == 0: out.append(cur + [p])
            k = (k + 1) % len(pattern); left = pattern[k]; cur = [p]
        left -= L - at; cur.append(b)
    return out + ([cur] if k % 2 == 0 and len(cur) > 1 else [])

class Sheet:
    def __init__(s):
        s.items = []
        s.once = None   # a set when repeated ordinates are hidden: the (axis, label, tolerance) drawn so far
        s.model = None   # {place, views, dims} for NX to draw with real views and dimensions of the 3D part (reference.build); each has its items = [(from, to)] on this sheet
        s.links = []   # every witness line and leader: dict(at=feature point, end=label end, path, label, kind)
        s.groups, s.ngroups = {}, 0  # item index -> measurement label id: the texts of one label (value, tolerance stack, note) move together
        s.leads = {}   # label id -> [(poly item index, full path, fixed)]: the lines that reach the label, redrawn when it moves
        s.ctx, s.tags = {}, {}   # what each text is (item index -> tag dict), for the drawing-to-Excel import (sheetdata.py)
    @contextmanager
    def role(s, **tag):
        """Texts drawn inside are tagged with these keys on top of the outer ones: k = kind (ordinate, callout,
        title block, note ...), v = view, a = axis X/Y/Z, f = title-block or table field, p = part of a label."""
        old = s.ctx; s.ctx = {**old, **tag}
        try: yield
        finally: s.ctx = old
    def lead(s, g, n, path, fixed):
        """Line item n reaches label g: when the label moves, the vertices of `path` after the first `fixed`
        move with it and the rest (the feature end: dot, arrow, witness at the part) stay."""
        s.leads.setdefault(g, []).append((n, path, fixed))
    def group(s, n0):
        """Make the texts drawn since item n0 one measurement label (the SVG's data-g: dragged as one in the preview)."""
        s.ngroups = g = s.ngroups + 1   # a new id, also when an outer label takes in an inner one
        s.groups.update((n, g) for n in range(n0, len(s.items)) if s.items[n][0] == "T")
    def poly(s, pts, layer="VISIBLE"): s.items.append(("P", pts, layer))
    def line(s, x1, y1, x2, y2, layer="BORDER"): s.poly([(x1, y1), (x2, y2)], layer)
    def text(s, x, y, t, h=3.5, anchor="start", rot=0, **tag):
        if s.ctx or tag: s.tags[len(s.items)] = {**s.ctx, **tag}
        s.items.append(("T", x, y, str(t), h, anchor, rot))
    def rect(s, x1, y1, x2, y2, layer="BORDER"): s.poly([(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)], layer)
    def dot(s, x, y, r=.3): s.poly([(x + r * math.cos(a * math.pi / 4), y + r * math.sin(a * math.pi / 4)) for a in range(9)], "DIM")
    def arrow(s, x, y, dx, dy, L=3.5, w=1.0):
        px, py = -dy, dx
        s.poly([(x - dx*L + px*w, y - dy*L + py*w), (x, y), (x - dx*L - px*w, y - dy*L - py*w)], "DIM")
    def dtext(s, x, y, label, tol, h=3.5, anchor="middle", rot=0, hs=None):
        """Dimension text. tol (from dim_tol): ('pm', v) prints ±v; ('lim', (upper, lower, star)) stacks
        '+u / -l' (0 for a zero side), '*' marking steel stock; anything else prints no tolerance."""
        k, v = tol; main, stack, star = label, None, ""; n0 = len(s.items)
        f = lambda x: f"{x:+g}" if x else "0"
        if k == "pm": main += f" \u00b1{v:g}"
        elif k == "lim": stack, star = (f(v[0]), f(v[1])), " *" if v[2] else ""
        W = lambda t, sz: stringWidth(t, "Helvetica", sz)   # true widths (the PDF font; the SVG's Arial has the same metrics)
        hs = hs or (2.4 if h >= 3.2 else h * .72); wm = W(main, h); ws = max(W(t, hs) for t in stack) if stack else 0
        total = wm + ((1.5 + ws) if stack else 0) + W(star, h)
        u0 = {"start": 0, "middle": -total / 2, "end": -total}[anchor]; r = math.radians(rot)
        G = lambda u, w: (x + (u0 + u) * math.cos(r) - w * math.sin(r), y + (u0 + u) * math.sin(r) + w * math.cos(r))
        end = anchor == "end"   # anchor each piece on the side facing the witness line, so no width error reaches it
        s.text(*G(wm if end else 0, 0), main, h, "end" if end else "start", rot, p="value")
        if stack:
            mid = h / 2   # the stack is centred on the label: upper half above its middle, lower half below
            s.text(*G(wm + 1.5, mid + .25), stack[0], hs, "start", rot, p="upper"); s.text(*G(wm + 1.5, mid - .25 - hs), stack[1], hs, "start", rot, p="lower")
            s.text(*G(total if end else wm + 1.5 + ws, 0), star, h, "end" if end else "start", rot, p="star")
        s.group(n0)

    def ordinates(s, items, side, edge, geo=None, h=2.5):
        """Ordinate dims along one view edge. items = [(p, f, label, tol)]: p = sheet position along the edge,
        f = the feature's sheet coordinate across it, or None to take the view vertex at p nearest the edge
        (geo: the view's vertices on the sheet). A thin witness line starts 1 mm off the feature, which gets
        a dot, runs square to the edge and 2 mm past it, jogs sideways only where spread moved the label,
        then runs straight to the text."""
        if s.once is not None:   # repeats hidden: a level already dimensioned on this axis, with the same tolerance, is left out
            key = lambda i: (s.ctx.get("a"), re.sub(r" \(\d+x\)$", "", i[2]), i[3]); zero = lambda i: i[2] == DATUM[0]
            items = [i for i in items if zero(i) or key(i) not in s.once]; s.once.update(map(key, items))
            if all(map(zero, items)): return   # 0.000 stays with the levels measured from it
        items = sorted(items, key=lambda i: i[0]); o = 1 if side in ("top", "right") else -1; k = 0 if side in ("top", "bottom") else 1
        P = (lambda u, w: (u, w)) if k == 0 else (lambda u, w: (w, u))   # (along, across) -> sheet (x, y)
        pitch = PITCH_STACKED if any(i[3][0] == "lim" for i in items) else PITCH
        # a side column stays below the top edge's witness jogs (2 to 6 mm above the view) and labels:
        # its highest label's text (1.6 mm above the line it sits on) ends level with the view's top
        hi = float(geo[:, 1].max()) - 1.6 if k == 1 and geo is not None and len(geo) else math.inf
        qs = spread([i[0] for i in items], pitch, hi)
        # the jog band is as deep as the widest jog needs to stay steeper than 60° off the edge (4 to 12 mm):
        # a long shallow jog runs alongside its neighbours and nobody can tell which label it reaches
        d = min(max(4, max((abs(q - i[0]) for i, q in zip(items, qs)), default=0) * .58), 12); e = edge + (d + 6) * o
        with s.role(k="ordinate", side=side):
            for (p, f, lab, tol), q in zip(items, qs):
                if f is None: p, f = reach(geo, p, k, o, edge)
                path = [P(p, f + o), P(p, edge + 2 * o), P(q, edge + (2 + d) * o), P(q, e)] if abs(q - p) > 1e-6 else [P(p, f + o), P(p, e)]
                s.dot(*P(p, f)); n = len(s.items); s.poly(path, "DIM_WITNESS"); s.links.append(dict(at=P(p, f), end=P(q, e), path=path, label=lab, kind="ordinate"))
                if k == 0: s.dtext(q + h * .35, e + o, lab, tol, h, "start" if o > 0 else "end", rot=90)
                else: s.dtext(e + o, q - h * .35, lab, tol, h, "start" if o > 0 else "end")
                # a moved label: the witness stays square to the edge up to its knee, the jog stretches, the last leg follows
                s.lead(s.ngroups, n, [P(p, f + o), P(p, edge + 2 * o), P(q, edge + (2 + d) * o), P(q, e)], 2)

    def leader(s, at, to, label, tip="arrow"):
        """Leader from a feature point `at` (arrowhead on an edge or circle, dot inside an area) to `to`:
        straight, or with one jog: the route that crosses no text and the fewest witness lines and leaders
        already drawn, straight on a tie. `at` never moves.
        # shortcut: greedy leader routing with one jog; upgrade to a real router if dense parts still cross lines."""
        (ax, ay), (bx, by) = at, to; boxes = [text_box(it) for it in s.items if it[0] == "T"]
        jogs = [(ax, by), (bx - 3, ay)] + [(ax + t * (bx - ax), y) for y in (ay, by) for t in (.25, .5, .75)]
        segs = [(a, b) for l in s.links for a, b in zip(l["path"], l["path"][1:])]
        cost = lambda pl: (any(_clip([pl], *b) for b in boxes), sum(_crosses(a, b, c, d) for a, b in zip(pl, pl[1:]) for c, d in segs))
        path = min([[at, to]] + [[at, j, to] for j in jogs], key=cost)
        s.poly(path, "DIM"); s.links.append(dict(at=at, end=to, path=path, label=label, kind="leader"))
        if tip == "dot": s.dot(ax, ay); return
        n = math.hypot(ax - path[1][0], ay - path[1][1]) or 1; s.arrow(ax, ay, (ax - path[1][0]) / n, (ay - path[1][1]) / n)

    def label(s, cands, t, h, force=True):
        """Text t at the first (x, y, anchor) in cands whose box no witness line or leader crosses; else at
        the first when force, or nowhere. True when a clear spot was found."""
        pls = [l["path"] for l in s.links]
        c = next((c for c in cands if not _clip(pls, *text_box(("T", *c[:2], t, h, c[2], 0)))), None)
        if c or force: s.text(*(c or cands[0])[:2], t, h, (c or cands[0])[2])
        return c is not None

    def numbered(s):
        """The text items in data-i order: as drawn, but measured dimensions after all others, so that adding or removing one never
        renumbers the rest (saved hand edits still find their text). GD&T is drawn after the edits and stays last."""
        late = {"custom": 1, "custom flag": 1, "gdt": 2}; tag = lambda n: s.tags.get(n, {})
        return sorted((n for n, it in enumerate(s.items) if it[0] == "T"), key=lambda n: 1 if tag(n).get("p") == "custom" else late.get(tag(n).get("k"), 0))

    def edit(s, edits):
        """Hand edits made on the sheet: [{i, was, text, dx, dy}], i = the text's data-i in the SVG. An edit applies
        only while text i still reads `was`, so a rebuild with other options never puts it on the wrong text.
        text None keeps the text (a moved label), empty hides it (the item stays, so later indices do not shift);
        dx, dy move it (sheet mm): the value is never recomputed and no geometry moves, but the witness line or
        leaders that reach a moved measurement label follow it (Sheet.leads).
        Returns the number of edits applied."""
        ts = s.numbered(); done, moved = 0, {}
        for e in edits:
            if e["i"] >= len(ts) or s.items[ts[e["i"]]][3] != e["was"]: continue
            n = ts[e["i"]]; _, x, y, t, h, a, rot = s.items[n]; done += 1
            s.items[n] = ("T", x + e["dx"], y + e["dy"], t if e.get("text") is None else e["text"], h, a, rot)
            if (e["dx"] or e["dy"]) and n in s.groups: moved.setdefault(s.groups[n], (e["dx"], e["dy"]))
        for g, (dx, dy) in moved.items():   # the lines that reach a moved label follow it
            for k, path, fixed in s.leads.get(g, ()):
                s.items[k] = ("P", path[:fixed] + [(x + dx, y + dy) for x, y in path[fixed:]], s.items[k][2])
        return done

    def tag(s, n):
        """What text item n is (its role tags and measurement label id g), {} for a plain text."""
        t = dict(s.tags.get(n, {}))
        if n in s.groups: t["g"] = s.groups[n]
        return t

    def records(s):
        """Every text on the sheet with its tags: what the exports carry for sheetdata.py to read back.
        i = data-i, t = text, x / y = sheet mm (y up), h = height, r = rotation; hidden texts are left out."""
        out = []
        for i, n in enumerate(s.numbered()):
            it = s.items[n]; _, x, y, t, h, a, rot = it
            if t: out.append({"i": i, "t": t, "x": round(x, 2), "y": round(y, 2), "h": round(h, 2), "r": round(rot, 1), **s.tag(n)})
        return out

    def svg(s):
        paths = {l: [] for l in LAYERS}; txt = []; ids = {n: i for i, n in enumerate(s.numbered())}
        for n, it in enumerate(s.items):
            if it[0] == "P":
                p = it[1]; paths[it[2]].append(f"M{p[0][0]:.2f} {H_SHEET-p[0][1]:.2f}" + "".join(f"L{x:.2f} {H_SHEET-y:.2f}" for x, y in p[1:]))
            else:
                _, x, y, t, h, a, rot = it; y = H_SHEET - y; i = ids[n]   # data-i: the text's index for Sheet.edit
                if not t: continue
                tr = f' transform="rotate({-rot} {x:.2f} {y:.2f})"' if rot else ""
                g = f' data-g="{s.groups[n]}"' if n in s.groups else ""   # a measurement label: draggable in the preview
                tg = s.tag(n); g += f' data-tag="{escape(json.dumps(tg, ensure_ascii=False))}"' if tg else ""   # read back by sheetdata.py
                txt.append(f'<text data-i="{i}"{g} x="{x:.2f}" y="{y:.2f}" font-size="{h:.2f}" text-anchor="{a}"{tr}>{escape(t)}</text>')
        o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W_SHEET}mm" height="{H_SHEET}mm" viewBox="0 0 {W_SHEET} {H_SHEET}"><rect width="{W_SHEET}" height="{H_SHEET}" fill="#fff"/>']
        for l in LAYERS:
            if paths[l]:
                c, w, d = STY[l]
                o.append(f'<path d="{"".join(paths[l])}" fill="none" stroke="#{int(c[0]*255):02x}{int(c[1]*255):02x}{int(c[2]*255):02x}" stroke-width="{w}"' + (f' stroke-dasharray="{",".join(map(str, d))}"' if d else "") + ' stroke-linejoin="round"/>')
        return "".join(o) + '<g font-family="Arial,Helvetica,sans-serif" fill="#000">' + "".join(txt) + "</g></svg>"

    def dxf(s, path):
        import ezdxf
        from ezdxf.enums import TextEntityAlignment as A
        d = ezdxf.new("R2010", setup=True); m = d.modelspace()
        for n, col, lt in (("VISIBLE", 7, "CONTINUOUS"), ("HIDDEN", 8, "DASHED"), ("DIM", 7, "CONTINUOUS"), ("BORDER", 7, "CONTINUOUS"), ("TEXT", 7, "CONTINUOUS"),
                             ("HATCH", 8, "CONTINUOUS"), ("CHAIN", 7, "DASHDOT"), ("DIM_WITNESS", 7, "CONTINUOUS")):
            d.layers.add(n, color=col, linetype=lt, lineweight=round(STY[n][1] * 100))   # same widths as SVG / PDF
        al = {"start": A.LEFT, "middle": A.CENTER, "end": A.RIGHT}; d.appids.new(XDATA_APP)
        for n, it in enumerate(s.items):
            if it[0] == "P": m.add_lwpolyline(it[1], dxfattribs={"layer": it[2]})
            elif it[3] and _has_symbol(it[3]):   # pieces of text and stroked symbols; the first piece carries the whole text
                _, x, y, t, h, a, rot = it; runs, W = text_runs(t, h); off = {"start": 0, "middle": -W / 2, "end": -W}[a]
                ux, uy = math.cos(math.radians(rot)), math.sin(math.radians(rot)); at = lambda u, v: (x + u * ux - v * uy, y + u * uy + v * ux)
                first = True
                for rx, piece, st in runs:
                    if st:
                        for line in st: m.add_lwpolyline([at(off + u, v) for u, v in line], dxfattribs={"layer": "TEXT"})
                        continue
                    e = m.add_text(piece, height=h, rotation=rot, dxfattribs={"layer": "TEXT"}).set_placement(at(off + rx, 0), align=A.LEFT)
                    e.set_xdata(XDATA_APP, [(1000, json.dumps({**s.tag(n), "t": t} if first else {"cont": 1}, ensure_ascii=False)[:255])]); first = False
            elif it[3]:
                e = m.add_text(it[3], height=it[4], rotation=it[6], dxfattribs={"layer": "TEXT"}).set_placement((it[1], it[2]), align=al[it[5]])
                tg = s.tag(n)   # the text's tags ride on it as XDATA (one string, <= 255 chars), so CAD edits keep them
                if tg: e.set_xdata(XDATA_APP, [(1000, json.dumps(tg, ensure_ascii=False)[:255])])
        d.saveas(path)

    def nx(s):
        """The finished sheet for nx_sheet.py (inside NX): lines by layer, texts from their left end at the baseline, w = width; mm, y up.
        With `model`, its views and dimensions come apart: as data for a real one, and as lines and texts for when NX cannot make it."""
        own = [dict(x) for k in ("views", "dims") for x in (s.model or {}).get(k, ())]; taken = set()
        for x in own:
            ids = [i for a, b in x.pop("items") for i in range(a, b)]; taken.update(ids); was = x.pop("was", None); x.update(s._nx(ids))
            if was:   # a text changed or hidden by hand stays a text; a moved one moves the dimension
                now = [s.items[i] for i in range(was[0], was[0] + len(was[1]))]
                x["real"] = [t[3] for t in now] == [t[3] for t in was[1]]
                x["at"] = [x["at"][k] + max((n[1 + k] - o[1 + k] for n, o in zip(now, was[1])), key=abs) for k in (0, 1)]
        out = dict(w=W_SHEET, h=H_SHEET, probe=stringWidth("0123456789", "Helvetica", 1), **s._nx([i for i in range(len(s.items)) if i not in taken]))
        if s.model: n = len(s.model["views"]); out.update(place=s.model["place"], views=own[:n], dims=own[n:])
        return out

    def _nx(s, ids):
        lines, texts = {}, []; r4 = lambda pts: [(round(float(x), 4), round(float(y), 4)) for x, y in pts]
        for it in (s.items[i] for i in ids):
            if it[0] == "P":   # dashes cut here: NX would start its own pattern again on every short piece of a curve
                lines.setdefault(it[2], []).extend(map(r4, dashes(it[1], STY[it[2]][2]) if STY[it[2]][2] else [it[1]])); continue
            _, x, y, t, h, a, rot = it
            if not t.strip(): continue
            runs, W = text_runs(t, h); off = {"start": 0, "middle": -W / 2, "end": -W}[a]   # symbols are strokes, as in the DXF
            ux, uy = math.cos(math.radians(rot)), math.sin(math.radians(rot)); at = lambda u, v: (float(x + u * ux - v * uy), float(y + u * uy + v * ux))
            for rx, piece, st in runs:
                if st: lines.setdefault("DIM", []).extend(r4([at(off + u, v) for u, v in line]) for line in st); continue
                rx += stringWidth(piece[:len(piece) - len(piece.lstrip())], "Helvetica", h); piece = piece.strip()   # NX drops blanks at the ends
                if piece: px, py = at(off + rx, 0); texts.append(dict(t=piece, x=round(px, 4), y=round(py, 4), h=float(h), r=float(rot), w=round(stringWidth(piece, "Helvetica", h), 4)))
        return dict(lines=lines, texts=texts)

    def pdf(s, pdf_path):
        from reportlab.pdfgen import canvas
        from reportlab.lib.units import mm
        c = canvas.Canvas(pdf_path, pagesize=(W_SHEET * mm, H_SHEET * mm))
        # a PDF has no per-text attributes: all texts and their tags go into the Keywords entry, packed
        c.setSubject("Drawing Studio sheet"); c.setKeywords(PDF_KEY + base64.b64encode(zlib.compress(json.dumps(s.records()).encode())).decode())
        for it in s.items:
            if it[0] == "P":
                col, w, dash = STY[it[2]]; c.setStrokeColorRGB(*col); c.setLineWidth(w * mm); c.setDash([v * mm for v in dash] if dash else [])
                p = c.beginPath(); p.moveTo(it[1][0][0] * mm, it[1][0][1] * mm)
                for x, y in it[1][1:]: p.lineTo(x * mm, y * mm)
                c.drawPath(p, stroke=1, fill=0)
            elif it[3]:
                _, x, y, t, h, a, rot = it; c.saveState(); c.translate(x * mm, y * mm); c.rotate(rot); c.setFillColorRGB(0, 0, 0)
                c.setFont("Helvetica", h * mm)
                if _has_symbol(t):   # pieces of text and stroked symbols (TEXT_SYMBOLS)
                    runs, W = text_runs(t, h); off = {"start": 0, "middle": -W / 2, "end": -W}[a]
                    c.setStrokeColorRGB(0, 0, 0); c.setLineWidth(.08 * h * mm); c.setDash([])
                    for rx, piece, st in runs:
                        if not st: c.drawString((off + rx) * mm, 0, piece); continue
                        for line in st:
                            p = c.beginPath(); p.moveTo((off + line[0][0]) * mm, line[0][1] * mm)
                            for u, v in line[1:]: p.lineTo((off + u) * mm, v * mm)
                            c.drawPath(p, stroke=1, fill=0)
                else: {"start": c.drawString, "middle": c.drawCentredString, "end": c.drawRightString}[a](0, 0, t)
                c.restoreState()
        c.save()

def _edges(shape):
    """Every edge of the shape as a 3D polyline [(x, y, z)]."""
    out = []
    if shape is None or shape.IsNull(): return out
    ex = TopExp_Explorer(shape, TopAbs_EDGE)
    while ex.More():
        c = BRepAdaptor_Curve(TopoDS.Edge_s(ex.Current())); d = GCPnts_QuasiUniformDeflection(c, 0.02)
        pts = [d.Value(i) for i in range(1, d.NbPoints() + 1)] if d.IsDone() and d.NbPoints() > 1 else [c.Value(c.FirstParameter()), c.Value(c.LastParameter())]
        out.append([(p.X(), p.Y(), p.Z()) for p in pts]); ex.Next()
    return out

def _polylines(comp): return [[(x, y) for x, y, _ in pl] for pl in _edges(comp)]   # HLR output lies in z = 0

def project(comp, name, n, x, shape=None):
    """HLR is the slow step: cache per component+view so switching PROTO/NCT/CT is instant."""
    cache = comp.setdefault("_hlr", {})
    if name not in cache:
        a = HLRBRep_Algo(); a.Add(shape if shape is not None else comp["solid"])
        a.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(*n), gp_Dir(*x))))
        a.Update(); a.Hide(); h = HLRBRep_HLRToShape(a)
        cache[name] = ([p for c in (h.VCompound(), h.Rg1LineVCompound(), h.OutLineVCompound()) for p in _polylines(c)],
                       [p for c in (h.HCompound(), h.Rg1LineHCompound(), h.OutLineHCompound()) for p in _polylines(c)])
    return cache[name]

def analyse(comp, B, lo, hi):
    key = ("_an", B)
    if key in comp: return comp[key]
    ext, planes, area = {a: ([], []) for a in range(3)}, {a: {} for a in range(3)}, {a: {} for a in range(3)}
    for i, (f, _) in enumerate(comp["faces"]):
        sf = BRepAdaptor_Surface(f); t = sf.GetType()
        if t == GeomAbs_Plane:
            pl = sf.Plane(); n, p = pl.Axis().Direction(), pl.Location(); nn, pp = (n.X(), n.Y(), n.Z()), (p.X(), p.Y(), p.Z())
            for a in range(3):
                if abs(abs(_dot(nn, B[a])) - 1) < 1e-6:
                    d = round(_dot(pp, B[a]), 3); planes[a].setdefault(d, []).append(i)  # every step level, not only the ends
                    g = GProp_GProps(); BRepGProp.SurfaceProperties_s(f, g); area[a][d] = area[a].get(d, 0) + g.Mass()
                    for e, end in enumerate((lo[a], hi[a])):   # colours of the outer faces, low and high end
                        if abs(d - end) < 1e-3: ext[a][e].append(i)
    ext = {a: tuple(codes_of(comp, ids) for ids in v) for a, v in ext.items()}
    planes = {a: {d: codes_of(comp, ids) for d, ids in sorted(v.items()) if area[a][d] >= MIN_FACE_AREA} for a, v in planes.items()}
    comp[key] = (ext, holes(comp), planes); return comp[key]

def _steps(comp, B):
    """Plane faces square to U (floors, step and rib tops) of at least MIN_FACE_AREA:
    [(level along U, (lo, hi) along R, (lo, hi) along D, codes)], cached."""
    key = ("_steps", B)
    if key not in comp:
        out = []
        for f, code in comp["faces"]:
            sf = BRepAdaptor_Surface(f)
            if sf.GetType() != GeomAbs_Plane: continue
            n, p = sf.Plane().Axis().Direction(), sf.Plane().Location()
            if abs(abs(_dot((n.X(), n.Y(), n.Z()), B[2])) - 1) > 1e-6: continue
            g = GProp_GProps(); BRepGProp.SurfaceProperties_s(f, g)
            if g.Mass() >= MIN_FACE_AREA: out.append((_dot((p.X(), p.Y(), p.Z()), B[2]), _span([f], B[0]), _span([f], B[1]), [code] if code else []))
        comp[key] = out
    return comp[key]

def _cut(comp, B, k, d, lo, hi, bb):
    """The part cut by the plane square to B[k] at level d, seen like FRONT (k=1) or RIGHT (k=0):
    visible lines and the hatch boundary of the cut face, both in view coordinates."""
    n, xd = (_neg(B[1]), B[0]) if k == 1 else (B[0], B[1]); yd = _cross(n, xd)
    # remove the half between the viewer and the plane: the viewer sits on the +n side
    t = (lo[k] - 1, d) if k == 1 else (d, hi[k] + 1)
    m = max(range(3), key=lambda i: abs(B[k][i])); sg = B[k][m]
    a, b = [v - 1 for v in bb[:3]], [v + 1 for v in bb[3:]]
    a[m], b[m] = sorted((t[0] * sg, t[1] * sg))
    half = BRepAlgoAPI_Cut(comp["solid"], BRepPrimAPI_MakeBox(gp_Pnt(*a), gp_Pnt(*b)).Shape()).Shape()
    vis, _ = project(comp, f"SEC{B}{k}{d}", n, xd, half)
    segs, ex = [], TopExp_Explorer(half, TopAbs_FACE)
    while ex.More():   # the cut face: planes square to the normal at the plane level
        f = TopoDS.Face_s(ex.Current()); sf = BRepAdaptor_Surface(f); ex.Next()
        if sf.GetType() != GeomAbs_Plane: continue
        pl = sf.Plane(); nn = pl.Axis().Direction(); p = pl.Location()
        if abs(abs(_dot((nn.X(), nn.Y(), nn.Z()), B[k])) - 1) > 1e-6 or abs(_dot((p.X(), p.Y(), p.Z()), B[k]) - d) > 1e-4: continue
        for e in _edges(f):
            e2 = [(_dot(q, xd), _dot(q, yd)) for q in e]; segs += list(zip(e2, e2[1:]))
    return dict(k=k, d=d, hk=0 if k == 1 else 1, vis=vis, segs=segs)

MAX_SECTIONS = 3

def sections(comp, B, lo, hi, bb):
    """Up to MAX_SECTIONS cutting planes, square to D (seen like FRONT) or to R (seen like RIGHT). Each
    next plane is the one that shows the most holes and step / rib levels the earlier ones missed
    (a hole counts 3, a level 1); a plane must add at least 3 to be drawn. Candidates: hole axes and
    the middle of every step face. Each section dict also lists the holes and steps it covers."""
    key = ("_secs", B)
    if key in comp: return comp[key]
    hs = [h for h in holes(comp) if h["internal"] and h["kind"] in ("thru", "blind")]; steps = _steps(comp, B)
    def cover(k, d):
        return ({i for i, h in enumerate(hs) if abs(_dot(h["dir"], B[k])) < 1e-3 and abs(_dot(h["pos"], B[k]) - d) < .9 * h["r"]},
                {i for i, st in enumerate(steps) if st[1 + k][0] + 1e-3 < d < st[1 + k][1] - 1e-3})
    cand = {(k, round(_dot(h["pos"], B[k]), 3)) for h in hs for k in (1, 0) if abs(_dot(h["dir"], B[k])) < 1e-3}
    cand |= {(k, round(sum(st[1 + k]) / 2, 3)) for st in steps for k in (1, 0)}
    cov = {kd: cover(*kd) for kd in cand}; got_h, got_s, out = set(), set(), []
    while len(out) < MAX_SECTIONS:
        score = lambda kd: 3 * len(cov[kd][0] - got_h) + len(cov[kd][1] - got_s)
        free = [kd for kd in sorted(cand) if all(kd[0] != c["k"] or abs(kd[1] - c["d"]) > .5 for c in out)]
        kd = max(free, key=lambda kd: (score(kd), kd[0]), default=None)
        if kd is None or score(kd) < 3: break
        got_h |= cov[kd][0]; got_s |= cov[kd][1]
        out.append(dict(_cut(comp, B, *kd, lo, hi, bb), holes=[hs[i] for i in sorted(cov[kd][0])], steps=[steps[i] for i in sorted(cov[kd][1])]))
    comp[key] = out; return out

def _callout_key(k): return "callout", k[0].removesuffix(" (TYP)"), k[1]

def callouts(sh, groups, xr, ymax=H_SHEET - 14, once=False):
    """Leader callouts: groups = {(label, tol, note): [(x, y) point on the feature]}; equal features share
    a row with an n× count and one leader, to the one nearest the text (a note fans out to all of them).
    One text column at x >= xr, right of every feature; rows sorted bottom-up by their feature, each as
    level with it as the rows below allow, so leaders run flat and do not cross; the whole ladder slides
    down when its top row would pass ymax. Draw ordinates first: leaders are routed around them."""
    if sh.once is not None and once:   # repeats hidden: a size already called out in a main view is left out of sections and details
        groups = {k: p for k, p in groups.items() if k[1][0] == "note" or _callout_key(k) not in sh.once}
    elif sh.once is not None: sh.once.update(map(_callout_key, groups))
    rows, ladder = [], -1e9   # rows stay 8.5 mm apart even when the features are not level; a note line needs 5 mm more
    pick = lambda tol, pts: pts if tol[0] == "note" else [max(pts, key=lambda p: (p[0], p[1]))]
    for (label, tol, note), pts in sorted(groups.items(), key=lambda kv: max(p[1] for p in pick(kv[0][1], kv[1]))):
        ladder = max(max(p[1] for p in pick(tol, pts)) + 1.2, ladder + 8.5 + (5 if note else 0)); rows.append((label, tol, note, pts, ladder))
    drop = max(ladder - ymax, 0)   # shortcut: one column only; a very long ladder can still reach the views below, split into columns then
    tx = max([xr] + [p[0] + 12 for r in rows for p in r[3]])
    for label, tol, note, pts, ty in rows:
        ty -= drop; n = f"{len(pts)}×" if len(pts) > 1 and tol[0] != "note" else ""   # a note fans out without a count
        ls = []
        for p in pick(tol, pts): ls.append(len(sh.items)); sh.leader(p, (tx, ty), n + label)
        ls.append(len(sh.items)); sh.poly([(tx, ty), (tx + 6, ty)], "DIM")
        with sh.role(k="callout"):
            n0 = len(sh.items); sh.dtext(tx + 8, ty - 1.2, n + label, tol, anchor="start")
            if note: sh.text(tx + 8, ty - 5.7, note, 2.5, p="note")
        sh.group(n0)   # the callout and its note line are one label
        for k in ls:   # a moved callout: each leader's label end follows (its arrow stays), the shoulder moves whole
            pl = sh.items[k][1]; sh.lead(sh.ngroups, k, pl, 0 if k == ls[-1] else len(pl) - 1)

# ISO metric coarse tap drills (mm) -> thread. STEP files carry no thread, so a plain hole of exactly this size is taken as tapped.
# shortcut: a Ø5.0 dowel hole is called M6 too; read cosmetic threads or a thread colour when a model needs them told apart.
TAP_DRILLS = {2.5: "M3", 3.3: "M4", 4.2: "M5", 5.0: "M6", 6.8: "M8", 8.5: "M10", 10.2: "M12", 14.0: "M16", 17.5: "M20", 21.0: "M24"}

def thread(h):
    """'M8-6H' for a through or blind hole with no counterbore whose Ø is a coarse tap drill, else None."""
    if h["cbore"] or h["kind"] not in ("thru", "blind"): return None
    m = next((t for d, t in TAP_DRILLS.items() if abs(2 * h["r"] - d) < .005), None)
    return m and m + "-6H"

def hole_note(h, mode):
    """Second callout line. Plain words, not ASME symbols: the PDF's Helvetica has no glyphs for them.
    A counterbore carries its own plus-side tolerance from tolerances.HOLE_TOL; a tapped hole adds its thread."""
    parts = {"thru": ["THRU"], "blind": [f"DP {h['depth']:.3f}"]}.get(h["kind"], [])
    if thread(h): parts.append(thread(h) + (" THRU" if h["kind"] == "thru" else ""))
    bores = [f"CBORE Ø{d:.3f} +{hole_tol(d, mode):g}/0 DP {depth:.3f}" for d, depth, _ in h["cbore"]]
    parts += [f"{bores.count(b)}×{b}" if bores.count(b) > 1 else b for b in dict.fromkeys(bores)]   # the same bore at both ends: 2×
    return "  ".join(parts)

def dim_tol(feature, tol):
    """Printable tolerance for a feature kind and a colour tolerance, signed by tolerances.limits."""
    lim = limits(feature, tol)
    if lim is None: return tol   # ref or none: no tolerance on the dimension
    return ("pm", lim[0]) if lim[0] == -lim[1] else ("lim", (*lim, tol[0] == "sr"))

def plain(v):
    """A non-critical value with only the decimals it needs (1 to 3); the general tolerance governs it."""
    t = f"{v:.3f}".rstrip("0"); t += "0" if t.endswith(".") else ""
    return "0.0" if t == "-0.0" else t

def dim(value, codes, mode, feature, force=False):
    """(label, tol) of a dimension. Critical (functional colour, or force for hole features): 3 decimals
    and a tight steel-safe tolerance. Otherwise plain decimals and no tolerance of its own."""
    if not (force or critical(codes)): return plain(value), ("none", 0)
    return f"{value:.3f}", dim_tol(feature, governing(codes, mode) if critical(codes) else TIGHT[mode])

def level_info(comp, B):
    """{(axis, level): (signs of the outward normals along the axis, every face internal)} for the plane
    faces square to a basis axis (MIN_FACE_AREA and up), levels rounded like analyse()."""
    info = {}
    for x in plane_faces(comp):
        if not x or x[2] < MIN_FACE_AREA: continue
        for a in range(3):
            c = _dot(x[0], B[a])
            if abs(abs(c) - 1) < 1e-6:
                k = (a, round(_dot(x[1], B[a]), 3)); sg, ins = info.get(k, (set(), True)); info[k] = (sg | {1 if c > 0 else -1}, ins and x[3])
    return info

def face_dim(value, codes, mode, info, force=False, flip=1):
    """dim() of a face level. Steel removal moves a face against its outward normal, so a steel-removal
    (sr) face that looks back towards the datum grows its value: 'mating', +tol/0 (15.870 on the
    reference); one looking away shrinks it, 0/-tol. (INT) when every face on the level is internal.
    flip: -1 when the axis is measured from its high end (corner datum), so 'back towards the datum' is +normal."""
    sg, ins = info or (set(), False)
    feat = "mating" if sg == {-flip} and critical(codes) and governing(codes, mode)[0] == "sr" else "face"
    lab, t = dim(value, codes, mode, feat, force)
    return lab + (" (INT)" if ins else ""), t

DATUM = ("0.000", ("none", 0))   # the origin itself carries no tolerance

def hole_lim(h, mode):
    """Diameter tolerance of a hole callout from tolerances.HOLE_TOL: +tol/0 for a hole, 0/-tol for a boss."""
    return dim_tol("boss" if h["kind"] == "boss" else "hole", ("pm", hole_tol(2 * h["r"], mode)))

def hole_dim(h, mode):
    """(label, tol) of a hole callout. A counterbored through hole is a screw clearance: plain, under the
    general tolerance (Ø2.2 on the reference); its counterbore keeps a tolerance in hole_note(). A tap drill is plain too."""
    if h["cbore"] and h["kind"] == "thru" or thread(h): return f"Ø{plain(2 * h['r'])}", ("none", 0)
    return f"Ø{2 * h['r']:.3f}", hole_lim(h, mode)

def _area_pts(comp):
    """Two largest faces per colour (area, centroid) for the iso leaders."""
    if "_fp" not in comp:
        best = {}
        for f, code in comp["faces"]:
            if not code: continue
            g = GProp_GProps(); BRepGProp.SurfaceProperties_s(f, g); p = g.CentreOfMass()
            best.setdefault(code, []).append((g.Mass(), (p.X(), p.Y(), p.Z())))
        comp["_fp"] = {c: [p for _, p in sorted(v, reverse=True)[:2]] for c, v in best.items()}
    return comp["_fp"]

GENERAL_TOL = (("1 PLACES", "\u00b1.10 MM"), ("2 PLACES", "\u00b1.01 MM"), ("3 PLACES", "\u00b1.005 MM"),
               ("3 PLACES R", "+.01 MM"), ("3 PLACES R", "-.01 MM"), ("ANGULAR", "\u00b11/4\u00b0"))

def title_block(sh, m, scale_txt):
    """Title block from the request's meta (see app.Meta). Returns the top of the revision table,
    which grows upward above the block when there is more than one revision."""
    X0, X1, Y0, Y1, XL = 566, 906.4, 8, 108, 680; co = m["company"].upper()
    with sh.role(k="title block"): return _title_block(sh, m, scale_txt, X0, X1, Y0, Y1, XL, co)

REV_COLS = ("Date", "Rev", "Change description", "Drawn by", "Checked by", "Approved by")
MAX_REVS, MAX_GENERAL_TOL = 4, 6   # the API's limits (app.Meta)

def _spare(sh, n):
    """n empty texts in place of the rows a full title block would have, so every text drawn after the title block
    keeps its data-i whatever the number of revision or tolerance rows: saved hand edits (Sheet.edit) still find it."""
    for _ in range(n): sh.text(0, 0, "", 1)
def _title_block(sh, m, scale_txt, X0, X1, Y0, Y1, XL, co):
    sh.rect(X0, Y0, X1, Y1); sh.line(XL, Y0, XL, Y1)
    for y in (96, 84, 72, 60, 40, 28): sh.line(X0, y, XL, y)
    sh.line(590, 84, 590, Y1); sh.line(592, 60, 592, 84); sh.line(640, 60, 640, 84)
    T = sh.text
    T(568, 99, "POS", 3); T(593, 99, "DESCRIPTION DETAIL", 3); T(568, 87, m["pos"], 4, f="POS"); T(593, 87, m["description"], 4, f="Description")
    T(568, 75, "QUANTITY", 2.8); T(594, 75, "MATERIAL", 2.8); T(642, 75, "HEAT TREATMENT", 2.4)
    T(568, 63, m["quantity"], 4, f="Quantity"); T(594, 63, m["material"], 4, f="Material"); T(642, 63, m["heat"], 3.4, f="Heat treatment")
    T(623, 47, "COMPUTER GRAPHICS", 5.5, "middle"); T(568, 32, "FILE NAME: " + m["file_name"], 2.8 if len(m["file_name"]) < 30 else 2, f="File name", pre="FILE NAME: ")
    for i, l in enumerate(("NOTE: THIS DRAWING RESIDES ON THE", "      COMPUTER GRAPHICS SYSTEM.", "      ANY CHANGES TO THE DRAWING MUST", "      BE MADE THRU THE GRAPHICS SYSTEM.")): T(568, 24 - 4.5 * i, l, 2.6)
    # revision table: header on top, one 9 mm row per revision, the last row on y 90-99
    revs = m["revisions"] or [dict(rev="01", description="INITIAL RELEASE", date=m["date"])]
    top = 99 + 9 * len(revs); cols = [680, 722, 736, 820, 850, 878, X1]
    sh.rect(XL, 90, X1, top)
    for x in cols[1:-1]: sh.line(x, 90, x, top)
    for i in range(len(revs) + 1): sh.line(XL, 90 + 9 * i, X1, 90 + 9 * i)
    sh.line(XL, 82, X1, 82)
    for i, h in enumerate(("Date DD/MM/YY", "Rev", "Change Description", "Drawn By", "CheckedBy", "ApprovedBy")): T((cols[i] + cols[i+1]) / 2, top - 7, h, 2.4, "middle")
    for j, r in enumerate(revs):
        y = top - 16 - 9 * j
        for i, v in enumerate((r["date"] or m["date"], r["rev"], r["description"].upper(), m["drawn_by"], m["checked_by"], m["approved_by"])):
            T((cols[i] + cols[i+1]) / 2, y, v, 2.4 if i != 2 or len(v) < 32 else 1.8, "middle", k="revision", row=j, f=REV_COLS[i])
    _spare(sh, (MAX_REVS - len(revs)) * len(REV_COLS))
    T(682, 84, "STANDARD FILE NAME: 51050052mmdet", 2.6); T(906, 84, "DESCRIPTION : METRIC MOLD DETAIL FORMAT", 2.6, "end")
    T(690, 69, co, 11 if len(co) <= 8 else 6, f="Company")
    for cx in (684, 736):
        sh.poly([(cx + 2.2 * math.cos(a / 8 * 2 * math.pi), 72 + 2.2 * math.sin(a / 8 * 2 * math.pi)) for a in range(9)], "BORDER")
    for i, l in enumerate((f"THIS DRAWING IS THE PROPERTY OF {co} AND CONTAINS", f"{co} CONFIDENTIAL INFORMATION. THE REPRODUCTION, DISTRIBUTION AND", "UTILIZATION OF THIS DOCUMENT OR ITS RELATED CAD MATH DATA, AS WELL", "AS COMMUNICATION OFF ANY CONTENT TO OTHERS, WITHOUT EXPRESS", "AUTHORIZATION, IS PROHIBITED")): T(742, 79 - 2.8 * i, l, 1.7)
    sh.line(845, 44, 845, 82); sh.line(795, 44, 795, 66); sh.line(845, 66, X1, 66)
    T(876, 77, "THIRD ANGLE PROJECTION", 2.4, "middle")
    for i, l in enumerate((f'"{co} ISSUED" DRAWINGS HAVE BEEN CHECKED', "AND ARE INTENDED TO BE SOUND IN CONCEPT AND", "DIMENSIONALLY CORRECT.  SINCE OUR JOINT SUCCESS IS", "TO OUR MUTUAL BENEFIT, WE EXPECT OUR SUPPLIERS TO", "CHECK FOR ERRORS AND OMISSIONS AND TO REPORT THESE", f"TO THEIR {co} CONTACT BEFORE PROCEEDING.")): T(682, 63 - 2.7 * i, l, 1.8)
    T(682, 47.3, "MARK ALL SUB-ASSEMBLY DETAILS PER STANDARD", 1.4)
    T(682, 45.4, "51000074-S  DO NOT SCALE", 1.4)
    T(797, 64.5, "GENERAL TOLERANCE", 1.6)   # governs every dimension printed without its own tolerance
    for i, (a, b) in enumerate((r["places"], r["tol"]) for r in m["general_tol"]) if m["general_tol"] else enumerate(GENERAL_TOL):
        y = 61 - 3 * i; T(797, y, a.upper(), 2.1, k="general tolerance", row=i, f="Places"); T(843, y, b.upper(), 2.1, "end", k="general tolerance", row=i, f="Tolerance"); sh.line(795, y - 1.0, 845, y - 1.0)
    _spare(sh, 2 * (MAX_GENERAL_TOL - len(m["general_tol"] or GENERAL_TOL)))
    T(850, 61, f"SCALE:{scale_txt}", 3.2, f="Scale", pre="SCALE:")
    for i, (k, n) in enumerate((("3DR:", m["drawn_by"]), ("2DR:", m["drawn_2d"]), ("CK:", m["checked_by"]))):
        y = 55 - 4 * i; T(850, y, f"{k} {n}", 2.3, f=("3D drawn by", "2D drawn by", "Checked by")[i], pre=f"{k} "); T(904, y, "DATE: " + m["date"], 2, "end"); sh.line(845, y - 1.3, X1, y - 1.3)
    for i, h in enumerate(("TOOL NUMBER", "TOOL TYPE", "D/L", "SHEET NO.", "SHEET DATE")):
        x = (680, 770, 835, 850, 878)[i]; T(x + 2, 41.5, h, 2.6)
    for x in (770, 835, 850, 878): sh.line(x, Y0, x, 44)
    sh.line(XL, 44, X1, 44); sh.line(XL, 40, X1, 40)
    T(724, 17, m["tool_number"], 9, "middle", f="Tool number"); T(802, 17, m["tool_type"], 9, "middle", f="Tool type"); T(842, 17, m["dl"], 9, "middle", f="D/L")
    T(864, 14, m["sheet_no"], 5, "middle", f="Sheet no."); T(892, 14, m["date"], 4, "middle", f="Sheet date")
    return top

def datum_mark(sh, x, y):
    """'+ 0.000' crosshair at the datum origin of a view."""
    sh.line(x - 4, y, x + 4, y, "DIM"); sh.line(x, y - 4, x, y + 4, "DIM")
    sh.poly([(x + 1.5 * math.cos(a * math.pi / 8), y + 1.5 * math.sin(a * math.pi / 8)) for a in range(17)], "DIM")
    with sh.role(k="datum"): sh.label([(x + 2, y + 2, "start"), (x - 2, y + 2, "end"), (x + 2, y - 4.5, "start"), (x - 2, y - 4.5, "end")], "0.000", 2.5)

class DatumError(ValueError):
    """A custom datum the part cannot have (an offset off the part); the API answers 422."""

AXIS_ENDS = (("LEFT EDGE", "RIGHT EDGE"), ("FRONT EDGE", "BACK EDGE"), ("BOTTOM FACE", "TOP FACE"))   # low / high end of R, D, U

def datum_origin(lo, hi, which):
    """Datum origin per basis axis, the sign each axis is measured with, and the note text.
    which: 'model' = the model origin (signed values) when it lies on the part's bounding box, else 'corner';
    'corner' = the mold detail standard (reference 36048581-PM-A-3050): top right of the TOP view and the
    bottom face, every value a positive distance; or per axis {'x', 'y', 'z'} (R, D, U: left-right and
    front-back in TOP, height in FRONT), each 'min' | 'max' (that edge; values grow away from it, so
    positive) | 'centre' | 'origin' (model origin, low edge when it is off the part) | a number = mm in
    from the low edge. Centre, origin and offsets give signed values (+ to the right, back and up)."""
    if which == "model" and all(l - 1e-6 <= 0 <= h + 1e-6 for l, h in zip(lo, hi)): return [0.0] * 3, (1, 1, 1), "MODEL ORIGIN"
    if which in ("model", "corner"):
        return [hi[0], hi[1], lo[2]], (-1, -1, 1), "BOUNDING BOX CORNER" + (" (MODEL ORIGIN IS OFF THE PART)" if which == "model" else "")
    o, sg, words = [], [], []
    for a, n in enumerate("XYZ"):
        v, l, h, (low, high) = which[n.lower()], lo[a], hi[a], AXIS_ENDS[a]
        if v == "max": o.append(h); sg.append(-1); words.append(high); continue
        sg.append(1)
        if v == "min": o.append(l); words.append(low)
        elif v == "centre": o.append((l + h) / 2); words.append("CENTRE")
        elif v == "origin":
            on = l - 1e-6 <= 0 <= h + 1e-6; o.append(0.0 if on else l)
            words.append("MODEL ORIGIN" if on else low + " (MODEL ORIGIN IS OFF THE PART)")
        else:
            if not 0 <= v <= h - l + 1e-6: raise DatumError(f"datum {n} offset {v:g} mm is off the part: use 0 to {h - l:.3f}")
            o.append(l + v); words.append(f"{v:g} FROM {low}")
    return o, tuple(sg), ", ".join(f"{n} {w}" for n, w in zip("XYZ", words))

PICK_TOL = 0.5   # mm: least room for a clicked point off the true face; datum_pick adds the viewer mesh's deflection

def datum_pick(comp, point, orient="auto"):
    """Snap a point clicked on the part in the 3D view to a datum, in drawing terms (see datum_origin()):
    on a cylinder (hole, boss, arc) square to a drawing axis, its centre on the two other axes; on a flat
    face square to a drawing axis, its level on that axis. Returns {'x', 'y', 'z': mm from the low edge,
    or None for an axis the pick does not set, 'label'}. DatumError for anything else.
    # shortcut: tests every face (bounding boxes first); index the faces when parts reach thousands of them."""
    if "_bb" not in comp: comp["_bb"] = bbox(comp["solid"])   # the precise box is slow; picks repeat
    bb = comp["_bb"]; B = basis(orient, bb); lo, _ = extents(bb, B)
    tol = max(PICK_TOL, math.dist(bb[:3], bb[3:]) * .004 + .1)   # cad.describe meshes curved faces to diag * 0.004
    v = BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex(); best = (tol, None)
    for f, _ in comp["faces"]:
        b = Bnd_Box(); BRepBndLib.Add_s(f, b); b.Enlarge(best[0])
        if b.IsOut(gp_Pnt(*point)): continue
        d = BRepExtrema_DistShapeShape(v, f)
        if d.IsDone() and d.Value() < best[0]: best = (d.Value(), f)
    if best[1] is None: raise DatumError("no face of this part at the picked point")
    sf = BRepAdaptor_Surface(best[1]); t = sf.GetType()
    out = dict(x=None, y=None, z=None, label="")
    if t in (GeomAbs_Plane, GeomAbs_Cylinder):
        ax = sf.Plane().Axis() if t == GeomAbs_Plane else sf.Cylinder().Axis()
        n, p = ax.Direction(), ax.Location(); n, p = (n.X(), n.Y(), n.Z()), (p.X(), p.Y(), p.Z())
        a = next((k for k in range(3) if abs(abs(_dot(n, B[k])) - 1) < 1e-6), None)
        if a is not None:
            set_ = [a] if t == GeomAbs_Plane else [k for k in range(3) if k != a]
            for k in set_: out["xyz"[k]] = round(_dot(p, B[k]) - lo[k], 3)
            r = sf.Cylinder().Radius() if t == GeomAbs_Cylinder else 0
            what = f"Ø{2 * r:.3f} CENTRE" if t == GeomAbs_Cylinder else "FACE"
            out["label"] = f"{what} ({', '.join('XYZ'[k] for k in set_)})"
            return out
    raise DatumError("pick a hole, a round or a flat face square to the drawing axes")

class Free:
    """Free sheet space on a C mm grid: everything drawn so far is taken, plus the given solid boxes
    (the views) and the margin outside the border. find() returns the free spot nearest a wish point."""
    C = 2.0

    def __init__(s, sh, solid=()):
        C = s.C; s.g = np.zeros((int(H_SHEET / C) + 2, int(W_SHEET / C) + 2), bool)
        s.mark(0, 0, W_SHEET, 11); s.mark(0, H_SHEET - 11, W_SHEET, H_SHEET); s.mark(0, 0, 11, H_SHEET); s.mark(W_SHEET - 11, 0, W_SHEET, H_SHEET)
        seg = np.array([(*p, *q) for it in sh.items if it[0] == "P" for p, q in zip(it[1], it[1][1:])] or np.zeros((0, 4)))
        n = (np.maximum(abs(seg[:, 2] - seg[:, 0]), abs(seg[:, 3] - seg[:, 1])) / (C / 2)).astype(int) + 2   # samples per segment
        i = np.repeat(np.arange(len(seg)), n); t = (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)) / np.repeat(n - 1, n)
        xs, ys = seg[i, 0] + (seg[i, 2] - seg[i, 0]) * t, seg[i, 1] + (seg[i, 3] - seg[i, 1]) * t
        s.g[np.clip(ys / C, 0, s.g.shape[0] - 1).astype(int), np.clip(xs / C, 0, s.g.shape[1] - 1).astype(int)] = True
        for it in sh.items:
            if it[0] == "T": s.mark(*text_box(it))
        for r in solid: s.mark(*r)

    def mark(s, x0, y0, x1, y1):
        C = s.C; s.g[max(int(y0 // C), 0):int(y1 // C) + 1, max(int(x0 // C), 0):int(x1 // C) + 1] = True

    def find(s, w, h, wish):
        """Lower-left corner of a free w x h box (mm) closest to wish, marked as taken; None if none fits."""
        C = s.C; wc, hc = int(math.ceil(w / C)) + 1, int(math.ceil(h / C)) + 1
        if hc >= s.g.shape[0] or wc >= s.g.shape[1]: return None
        S = np.pad(s.g.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        busy = S[hc:, wc:] - S[:-hc, wc:] - S[hc:, :-wc] + S[:-hc, :-wc]
        ys, xs = np.nonzero(busy == 0)
        if not len(ys): return None
        j = np.argmin((xs * C + w / 2 - wish[0]) ** 2 + (ys * C + h / 2 - wish[1]) ** 2)
        x, y = xs[j] * C, ys[j] * C; s.mark(x, y, x + w, y + h); return x, y

def band(labels):
    """Sheet room an ordinate label column needs: the 11 mm witness run plus the longest (label, tol),
    12 mm more for a printed tolerance (stack and steel-stock star). 6 when there are no labels."""
    return 12 + max((.62 * 2.5 * len(l) + (12 if t[0] in ("pm", "lim") else 0) for l, t in labels), default=-6)

def _fit(free, w, h, pad, s, wish, scales):
    """Largest scale in `scales` (not above s) at which the w x h model view plus pad = (left, right,
    bottom, top) margins finds free space; (scale, (x, y) of the view's lower-left) or None."""
    for ss in scales:
        spot = free.find(w * ss + pad[0] + pad[1], h * ss + pad[2] + pad[3], wish)
        if spot: return ss, (spot[0] + pad[0], spot[1] + pad[2])
    return None

def draw_section(sh, free, sec, letter, B, lo_hi, s, top, mode, o, sg, wish, lv, floors):
    """Section <letter>-<letter> in free space (main scale, or smaller down to s/4), with its hole
    callouts, depth / step levels from the datum, and the cutting-plane line on the TOP view.
    o, sg: datum_origin(). lv: level_info(). floors: {level: colours}, as the main views use. Returns the scale it was drawn at, or 0 when it found no free space.
    # shortcut: a section that finds no free space at s/4 is left out (build notes it); a second sheet would hold it."""
    lo, hi = lo_hi; tx, ty, Wx, Dy = top; k, d, hk = sec["k"], sec["d"], sec["hk"]
    w, h = hi[hk] - lo[hk], hi[2] - lo[2]
    # left / bottom: {level: (label, tol, true point in section coordinates, or None for the geometry there)}
    groups, left, bottom, seen = {}, {round(o[2], 3): (*DATUM, (o[hk], o[2]))}, {}, {}
    for lvl, *_, codes in sec["steps"]:   # step / rib / floor levels the plane crosses
        if abs(lvl - o[2]) > 5e-4: left.setdefault(round(lvl, 3), (*face_dim((lvl - o[2]) * sg[2], floors.get(round(lvl, 3), codes), mode, lv.get((2, round(lvl, 3))), flip=sg[2]), None))
    def tag(v, a, lab):   # a hole or counterbore floor inside the part is internal; (nx) when several holes share it
        if not lo[a] + .005 < v < hi[a] - .005: return lab
        n = seen[a, round(v, 3)] = seen.get((a, round(v, 3)), 0) + 1
        return lab + " (INT)" + (f" ({n}x)" if n > 1 else "")
    for c in sec["holes"]:   # a hole off the plane shows as a narrower slot: half-width of the cut chord
        sv = _dot(c["dir"], B[2]); hd = lambda v: dim(v, c["codes"], mode, "hole", True)   # depth: removal deepens it
        half = math.sqrt(max(c["r"] ** 2 - (_dot(c["pos"], B[k]) - d) ** 2, 0))
        if abs(abs(sv) - 1) < 1e-3:   # hole axis vertical in the section: its depth levels go on the left edge
            ends = [v * sv for v in c["span"]] + [v * sv for b in c["cbore"] for v in b[2]]
            for v in {round(x, 3): x for x in ends}.values(): lab, t = hd((v - o[2]) * sg[2]); left[round(v, 3)] = (tag(v, 2, lab), t, None)
            ctr, rng = _dot(c["pos"], B[hk]), sorted(v * sv for v in c["span"])
            wall = (ctr + half, sum(rng) / 2)
        else:                         # hole axis horizontal: centre height on the left, depth levels at the bottom
            sd = _dot(c["dir"], B[hk]); ctr = _dot(c["pos"], B[2]); rng = sorted(v * sd for v in c["span"])   # sd, not sg: sg holds the datum signs
            lab, t = dim((ctr - o[2]) * sg[2], c["codes"], mode, "face", True); left[round(ctr, 3)] = (lab + " (CEN)", t, (rng[0], ctr))
            for v in rng: lab, t = hd((v - o[hk]) * sg[hk]); bottom[round(v, 3)] = (tag(v, hk, lab), t, None)
            wall = (sum(rng) / 2, ctr + half)
        groups.setdefault((*hole_dim(c, mode), hole_note(c, mode)), []).append(wall)
    pad = (band([v[:2] for v in left.values()]), 70 if groups else 8, 8 + band([v[:2] for v in bottom.values()]), 8)
    got = _fit(free, w, h, pad, s, wish, [x for x in SCALES if s / 4 - 1e-9 <= x <= s])
    if not got: return 0
    ss, (sx, sy) = got
    T = lambda x, y: (sx + (x - lo[hk]) * ss, sy + (y - lo[2]) * ss)
    for seg in hatch([(T(*a), T(*b)) for a, b in sec["segs"]], HATCH_PITCH): sh.poly(seg, "HATCH")
    for pl in sec["vis"]: sh.poly([T(a, b) for a, b in pl], "VISIBLE")
    geo = np.array([T(*q) for pl in sec["vis"] for q in pl]).reshape(-1, 2)
    with sh.role(a="Z"): sh.ordinates([(T(*pt)[1], T(*pt)[0], lab, tol) if pt else (sy + (v - lo[2]) * ss, None, lab, tol) for v, (lab, tol, pt) in left.items()], "left", sx, geo)
    if bottom:
        with sh.role(a="XYZ"[hk]): sh.ordinates([(sx + (v - lo[hk]) * ss, None, lab, tol) for v, (lab, tol, _) in bottom.items()], "bottom", sy, geo)
    datum_mark(sh, *T(o[hk], o[2]))
    callouts(sh, {key: [T(*p) for p in pts] for key, pts in groups.items()}, sx + w * ss + 6, sy + h * ss + pad[3] - 2, True)
    scale = "" if ss == s else f"  SCALE {ss:g}:1" if ss >= 1 else f"  SCALE 1:{1 / ss:g}"
    sh.text(sx + w * ss / 2, sy - pad[2] + 4, f"SECTION {letter}-{letter}" + scale, 4, "middle", k="view title")
    if k == 1:   # cutting plane seen edge-on in TOP as a horizontal line; arrows show the direction of sight (+D)
        yc = ty + (d - lo[1]) * s; sh.line(tx - 4, yc, tx + Wx * s + 4, yc, "CHAIN")
        ends = []
        for xe in (tx - 4, tx + Wx * s + 4):
            sh.line(xe, yc, xe, yc + 7, "DIM"); sh.arrow(xe, yc + 7, 0, 1, 2.5, .9)
            ends.append([(xe, yc + 9, "middle")] + [(xe + g * 1.5, yc + t, "start" if g > 0 else "end") for t in (4, 2, 6, 8) for g in (-1, 1)])
    else:        # vertical line; sight along -R
        xc = tx + (d - lo[0]) * s; sh.line(xc, ty - 4, xc, ty + Dy * s + 4, "CHAIN")
        ends = []
        for ye in (ty - 4, ty + Dy * s + 4):
            sh.line(xc, ye, xc - 7, ye, "DIM"); sh.arrow(xc - 7, ye, -1, 0, 2.5, .9)
            ends.append([(xc - 11, ye - 1.5, "middle")] + [(xc - t, ye + g, "middle") for t in (4, 2, 6, 8) for g in (1.5, -5.5)])
    with sh.role(k="section mark", v="TOP"):
        if not sum([sh.label(c, letter, 4, force=False) for c in ends]): sh.label(ends[0], letter, 4)   # a blocked end goes unlettered
    return ss

DETAIL_SCALES = (10, 5, 4)   # enlarged-detail ladder, largest first
DETAIL_BOX = 60              # mm of sheet a detail's window should fill at most
MAX_DETAILS = 5
SMALL = 0.02                 # a feature under 2% of the part's longest side is "small"
VIEW_AXES = {"RIGHT": (1, 2), "FRONT": (0, 2), "TOP": (0, 1)}   # basis axes of each view's (x, y)
VIEW_ALONG = {0: "RIGHT", 1: "FRONT", 2: "TOP"}                   # the view that looks along a basis axis

def detail_scale(win, s):
    """Largest ladder scale at which a win mm window fits DETAIL_BOX and is enlarged past the main scale s."""
    return next((x for x in DETAIL_SCALES if win * x <= DETAIL_BOX and x > s), None)

def detail_targets(comp, B, lo, hi):
    """Small features for enlarged details: small radii and bevels, and narrow plane faces (rib tops,
    step risers). [(view, (x, y) in view coordinates, callout or None)], callout = (kind, value, codes)."""
    L = max(h - l for h, l in zip(hi, lo)); thr = SMALL * L; out = []
    along = lambda d: next((j for j in range(3) if abs(abs(_dot(d, B[j])) - 1) < 1e-3), None)
    at = lambda v, p: tuple(_dot(p, B[i]) for i in VIEW_AXES[v])
    for c in arcs(comp):
        j = along(c["dir"])
        if j is not None and c["r"] < thr: out.append((VIEW_ALONG[j], at(VIEW_ALONG[j], c["pt"]), ("R", c["r"], c["codes"])))
    for b in bevels(comp):
        j = along(tuple(float(i == b["axis"]) for i in range(3)))
        if j is not None and max(b["legs"]) < thr:
            out.append((VIEW_ALONG[j], at(VIEW_ALONG[j], b["pt"]), ("CH", b["legs"][0], b["codes"]) if b["chamfer"] else ("ANG", b["angle"], [])))
    for f, code in comp["faces"]:
        sf = BRepAdaptor_Surface(f)
        if sf.GetType() != GeomAbs_Plane: continue
        n = sf.Plane().Axis().Direction(); a = along((n.X(), n.Y(), n.Z()))
        if a is None: continue
        others = [i for i in range(3) if i != a]; ext = [_span([f], B[i]) for i in others]
        q = min((0, 1), key=lambda i: ext[i][1] - ext[i][0])
        if ext[q][1] - ext[q][0] >= thr: continue
        g = GProp_GProps(); BRepGProp.SurfaceProperties_s(f, g)
        if g.Mass() < MIN_FACE_AREA: continue
        v = VIEW_ALONG[3 - a - others[q]]; P = g.CentreOfMass(); out.append((v, at(v, (P.X(), P.Y(), P.Z())), None))
    return out

def detail_windows(targets, win):
    """Merge targets within one window per view; the busiest MAX_DETAILS windows: [(view, centre, members)]."""
    left, out = list(targets), []
    while left:
        v, (x, y), _ = left[0]
        near = [t for t in left if t[0] == v and abs(t[1][0] - x) <= win / 2 and abs(t[1][1] - y) <= win / 2]
        xs, ys = [t[1][0] for t in near], [t[1][1] for t in near]
        out.append((v, ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2), near)); left = [t for t in left if t not in near]
    return sorted(out, key=lambda w: -len(w[2]))[:MAX_DETAILS]

def _crosses(p, q, r, t):
    """True when segments pq and rt cross away from their ends (lines meeting at a label end do not count)."""
    d = (q[0] - p[0]) * (t[1] - r[1]) - (q[1] - p[1]) * (t[0] - r[0])
    if abs(d) < 1e-12: return False
    u = ((r[0] - p[0]) * (t[1] - r[1]) - (r[1] - p[1]) * (t[0] - r[0])) / d; v = ((r[0] - p[0]) * (q[1] - p[1]) - (r[1] - p[1]) * (q[0] - p[0])) / d
    return 1e-6 < u < 1 - 1e-6 and 1e-6 < v < 1 - 1e-6

def _clip(pls, x0, y0, x1, y1):
    """Segments of the polylines inside the box (Liang-Barsky)."""
    out = []
    for pl in pls:
        if max(p[0] for p in pl) < x0 or min(p[0] for p in pl) > x1 or max(p[1] for p in pl) < y0 or min(p[1] for p in pl) > y1: continue
        for (ax, ay), (bx, by) in zip(pl, pl[1:]):
            dx, dy, t0, t1 = bx - ax, by - ay, 0.0, 1.0
            for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
                if p == 0:
                    if q < 0: t0 = 2; break
                elif p < 0: t0 = max(t0, q / p)
                else: t1 = min(t1, q / p)
            if t0 < t1: out.append([(ax + t0 * dx, ay + t0 * dy), (ax + t1 * dx, ay + t1 * dy)])
    return out

def draw_detail(sh, free, win_, letter, lines, planes, o, sg, mode, s, ds, win, to_sheet, lv):
    """DETAIL <letter> (ds:1): the view's lines inside a win x win window, enlarged, in free space;
    a circle on the parent view with a leader to its letter; plane levels inside the window as ordinates from the datum;
    radius / chamfer / angle callouts of its targets. Returns False when no free space is found."""
    v, (cx, cy), members = win_; h2 = win / 2; ax, ay = VIEW_AXES[v]
    x0, y0, x1, y1 = cx - h2, cy - h2, cx + h2, cy + h2
    groups = {}
    for _, p, co in members:
        if not co: continue
        kind, val, codes = co
        if kind == "ANG": key = (f"{val:.1f}°", ("none", 0), "")
        else: lab, t = dim(val, codes, mode, "radius" if kind == "R" else "edge"); key = ("R" + lab if kind == "R" else f"CH {lab}×45°", t, "")
        groups.setdefault(key, []).append(p)
    lab = lambda d, a, c: DATUM if abs(d - o[a]) < 5e-4 else face_dim((d - o[a]) * sg[a], c, mode, lv.get((a, d)), flip=sg[a])
    bot = {d: lab(d, ax, c) for d, c in planes[ax].items() if x0 < d < x1}; lef = {d: lab(d, ay, c) for d, c in planes[ay].items() if y0 < d < y1}
    pad = (band(lef.values()), 60 if groups else 6, 6 + band(bot.values()), 6)
    px, py = to_sheet(cx, cy)
    got = _fit(free, win, win, pad, ds, (px, py), [ds])
    if not got: return False
    _, (sx, sy) = got; T = lambda x, y: (sx + (x - x0) * ds, sy + (y - y0) * ds); S = win * ds
    segs = [(layer, [T(*q) for q in seg]) for layer, pls in lines for seg in _clip(pls, x0, y0, x1, y1)]
    for layer, seg in segs: sh.poly(seg, layer)
    sh.rect(sx, sy, sx + S, sy + S, "DIM"); geo = np.array([q for _, seg in segs for q in seg]).reshape(-1, 2)
    if bot:
        with sh.role(a="XYZ"[ax]): sh.ordinates([(T(d, 0)[0], None, *lt) for d, lt in bot.items()], "bottom", sy, geo)
    if lef:
        with sh.role(a="XYZ"[ay]): sh.ordinates([(T(0, d)[1], None, *lt) for d, lt in lef.items()], "left", sx, geo)
    # detail circle on the parent view, holding the whole window, and a leader to the letter: first
    # towards the detail, then turning 45° at a time until neither leader nor letter crosses anything
    sh.text(sx + S / 2, sy - pad[2] + 4, f"DETAIL {letter} ({ds:g}:1)", 4, "middle", k="view title")
    rr = (to_sheet(x1, y0)[0] - to_sheet(x0, y0)[0]) / math.sqrt(2)
    sh.poly([(px + rr * math.cos(t * math.pi / 24), py + rr * math.sin(t * math.pi / 24)) for t in range(49)], "DIM")
    boxes = [text_box(it) for it in sh.items if it[0] == "T"]; pls = [l["path"] for l in sh.links]
    base = math.atan2(sy + S / 2 - py, sx + S / 2 - px)
    for k in (0, 1, -1, 2, -2, 3, -3, 4):
        u = (math.cos(base + k * math.pi / 4), math.sin(base + k * math.pi / 4))
        c, e = (px + rr * u[0], py + rr * u[1]), (px + (rr + 7) * u[0], py + (rr + 7) * u[1])
        lx, ly = e[0] + 2.5 * u[0], e[1] + 2.5 * u[1] - 1.2; lb = text_box(("T", lx, ly, letter, 3.5, "middle", 0))
        overlap = any(lb[0] < b[2] and b[0] < lb[2] and lb[1] < b[3] and b[1] < lb[3] for b in boxes)
        if not overlap and not any(_clip([[c, e]], *b) for b in boxes) and not _clip(pls, *lb): break
    sh.line(*c, *e, "DIM"); sh.text(lx, ly, letter, 3.5, "middle", k="detail mark", v=v); sh.links.append(dict(at=c, end=e, path=[c, e], label=letter, kind="detail"))
    callouts(sh, {k: [T(*p) for p in ps] for k, ps in groups.items()}, sx + S + 6, sy + S + pad[3] - 2, True)
    return True

def engraving_table(sh, e, x=14, y=14):
    """Engraving table (app.Engraving) in the free bottom-left corner: label | value rows, cavity ids wrapped."""
    ids = e["cavities"] or ["-"]; lines = [", ".join(ids[i:i + 8]) for i in range(0, len(ids), 8)]
    rows = [("CHARACTER HEIGHT", f"{e['height']:.2f} mm"), ("DEPTH", f"{e['depth']:.2f} mm"),
            ("MIRRORED", "YES" if e["mirrored"] else "NO")] + [("CAVITY ID" if i == 0 else "", l) for i, l in enumerate(lines)]
    h = 6 * (len(rows) + 1); sh.rect(x, y, x + 120, y + h); sh.line(x + 42, y, x + 42, y + h - 6)
    sh.text(x + 60, y + h - 4.5, "ENGRAVING", 3.4, "middle", k="engraving", p="header")
    for i, (a, b) in enumerate(rows):
        yy = y + h - 6 * (i + 1); sh.line(x, yy, x + 120, yy)
        sh.text(x + 2, yy - 4.3, a, 2.5, k="engraving", p="label"); sh.text(x + 44, yy - 4.3, b, 2.5, k="engraving", f=a or "CAVITY ID")

WIRE_CUT_NOTE = "WIRE CUT POCKET TOLERANCE OVERALL +0.005mm (STEEL REMOVAL)"
ONCE_NOTE = "A LEVEL SEEN IN SEVERAL VIEWS IS DIMENSIONED ONCE"
CUSTOM_NOTE = "Cn = CUSTOM DIMENSION, POINT TO POINT TRUE LENGTH MEASURED IN 3D"

def custom_dim(sh, a, b, n, value):
    """Aligned dimension between sheet points a and b, 8 mm off the segment (up or left), flagged with a
    hexagon 'C<n>' past its end. value is the true 3D distance; the view may show the segment foreshortened.
    # shortcut: fixed 8 mm offset, no clash check with other dims; add a Free-grid search if they overlap."""
    (ax, ay), (bx, by) = a, b; L = math.hypot(bx - ax, by - ay) or 1; ux, uy = (bx - ax) / L, (by - ay) / L
    if ux < 0 or (ux == 0 and uy < 0): (ax, ay), (bx, by), ux, uy = (bx, by), (ax, ay), -ux, -uy   # read left to right
    px, py = -uy, ux   # ux >= 0, so this normal points up (or left on a vertical line)
    A, Bp = (ax + 8 * px, ay + 8 * py), (bx + 8 * px, by + 8 * py)
    for x, y in ((ax, ay), (bx, by)): sh.poly([(x + px, y + py), (x + 10 * px, y + 10 * py)], "DIM_WITNESS")
    sh.poly([A, Bp], "DIM"); sh.arrow(*A, -ux, -uy, L=min(3.5, L / 3)); sh.arrow(*Bp, ux, uy, L=min(3.5, L / 3))
    sh.links.append(dict(at=(ax, ay), end=(bx, by), path=[A, Bp], label=f"C{n}", kind="custom"))
    mx, my = (A[0] + Bp[0]) / 2 + px, (A[1] + Bp[1]) / 2 + py
    with sh.role(k="custom", f=f"C{n}"): sh.dtext(mx, my, value, ("none", 0), 2.5, "middle", math.degrees(math.atan2(uy, ux)))
    cx, cy = Bp[0] + 6 * ux, Bp[1] + 6 * uy   # the C<n> flag, a hexagon at the far end of the dimension line
    sh.poly([(cx + 3.6 * math.cos(k * math.pi / 3), cy + 3.6 * math.sin(k * math.pi / 3)) for k in range(7)], "DIM")
    sh.text(cx, cy - .9, f"C{n}", 2.2, "middle", k="custom flag", f=f"C{n}")

def _arc(cx, cy, r, a0=0, a1=360, n=24):
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * k / n)), cy + r * math.sin(math.radians(a0 + (a1 - a0) * k / n))) for k in range(n + 1)]

def _tangents(r, ang=60, L=1.1):   # two parallel lines tangent to a circle of radius r at the centre, slanted ang°
    d = (math.cos(math.radians(ang)), math.sin(math.radians(ang))); nx, ny = -d[1], d[0]
    return [[(o * r * nx - L * d[0], o * r * ny - L * d[1]), (o * r * nx + L * d[0], o * r * ny + L * d[1])] for o in (1, -1)]

# The 14 geometric characteristic symbols of ASME Y14.5 / ISO 1101 (as SolidWorks offers them), as strokes in a
# box from -1 to 1: lines, not font glyphs, so SVG, DXF and PDF all draw them the same.
GDT_SYMBOLS = {
    "straightness": [[(-1, 0), (1, 0)]],
    "flatness": [[(-1, -.5), (.6, -.5), (1, .5), (-.6, .5), (-1, -.5)]],
    "circularity": [_arc(0, 0, .9)],
    "cylindricity": [_arc(0, 0, .6)] + _tangents(.6),
    "line_profile": [_arc(0, -.45, .95, 0, 180)],
    "surface_profile": [_arc(0, -.45, .95, 0, 180) + [(.95, -.45)]],   # the arc closed by its base
    "angularity": [[(1, -.8), (-1, -.8), (.8, .8)]],
    "perpendicularity": [[(-1, -.8), (1, -.8)], [(0, -.8), (0, 1)]],
    "parallelism": [[(-.9, -.9), (-.2, .9)], [(.2, -.9), (.9, .9)]],
    "position": [_arc(0, 0, .6), [(-1, 0), (1, 0)], [(0, -1), (0, 1)]],
    "concentricity": [_arc(0, 0, .45), _arc(0, 0, .95)],
    "symmetry": [[(-1, 0), (1, 0)], [(-.6, .55), (.6, .55)], [(-.6, -.55), (.6, -.55)]],
    "circular_runout": [[(-.6, -.9), (.6, .9)], [(.15, .75), (.6, .9), (.6, .42)]],
    "total_runout": [[(-1, -.9), (-.3, .9)], [(-.75, .75), (-.3, .9), (-.3, .42)], [(.1, -.9), (.8, .9)], [(.35, .75), (.8, .9), (.8, .42)], [(-1, -.9), (.1, -.9)]],
}
GDT_H = 6.0    # mm: height of a feature control frame's cells and of a datum feature box
GDT_TEXT = 3.0

# Tolerance and datum text as the request gives it (app.GdtRow): "SØ0.05(M)(T)", "A-B(M)". A modifier in
# brackets is drawn as a symbol after the text, as SolidWorks' Material Modifiers: M = MMC, L = LMC, S = RFS,
# T = tangent plane, F = free state, P = projected zone, U = unequal profile (circled), ST = statistical (hexagon).
GDT_MODIFIERS = ("M", "L", "S", "T", "F", "P", "ST", "U")
_MOD_RE = re.compile(r"\((" + "|".join(GDT_MODIFIERS) + r")\)")

def _split_mods(t):
    """'Ø0.02(M)(P)' -> ('Ø0.02', ['M', 'P'])."""
    i = t.find("("); return (t, []) if i < 0 else (t[:i], _MOD_RE.findall(t[i:]))

def _mod_w(m): return 5.6 if m == "ST" else 3.6   # the room one modifier takes after its text

def _modifier(sh, x, y, m):
    """A modifier symbol centred at (x, y): the letter in a circle, or ST in a hexagon (statistical)."""
    if m == "ST": sh.poly([(x + 2.5 * u, y + 1.45 * v) for u, v in ((-1, 0), (-.6, 1), (.6, 1), (1, 0), (.6, -1), (-.6, -1), (-1, 0))], "DIM")
    else: sh.poly(_arc(x, y, 1.45), "DIM")
    sh.text(x, y - .95, m, 1.8 if m == "ST" else 2.1, "middle", p="modifier")

def _text_w(t):
    base, mods = _split_mods(t)
    return stringWidth(base, "Helvetica", GDT_TEXT) + (.5 + sum(_mod_w(m) for m in mods) if mods else 0)

def _with_mods(sh, x, cy, t, anchor="start", p="tolerance"):
    """Text t from x (or centred on x) with its modifiers drawn after it."""
    base, mods = _split_mods(t)
    x0 = x - _text_w(t) / 2 if anchor == "middle" else x
    sh.text(x0, cy - GDT_TEXT * .36, base, GDT_TEXT, "start", p=p)
    cur = x0 + stringWidth(base, "Helvetica", GDT_TEXT) + .5
    for m in mods: _modifier(sh, cur + _mod_w(m) / 2 - .4, cy, m); cur += _mod_w(m)

def gdt_frame(sh, at, rows, composite=False, below="", to=None, n=0):
    """A feature control frame as SolidWorks' Geometric Tolerance draws it, its lower-left corner at sheet point
    `at`: one or two rows (frame 1 on top) of [symbol | tolerance 1 | tolerance 2 | primary | secondary | tertiary],
    each row a dict like app.GdtRow, empty cells left out. composite = one symbol cell for both rows. below = a note
    under the frame. A leader runs from the top row's nearer end to `to` (arrow on the feature) when given. Its texts
    are one label (dragged as one in the preview) tagged k='gdt', n = its index in the request. Returns its box."""
    x0, y0 = at; H = GDT_H; n0 = len(sh.items); nr = len(rows); right = x0
    one = composite and nr > 1   # one symbol for the rows: its cell spans them all
    with sh.role(k="gdt", n=n, f=rows[0]["symbol"]):
        if one:
            sh.rect(x0, y0, x0 + H, y0 + nr * H, "DIM")
            sx, sy, r = x0 + H / 2, y0 + nr * H / 2, H * .3
            for st in GDT_SYMBOLS[rows[0]["symbol"]]: sh.poly([(sx + r * u, sy + r * v) for u, v in st], "DIM")
        for k, row in enumerate(rows):
            ry = y0 + (nr - 1 - k) * H; cy = ry + H / 2
            tols = [t for t in (row["tol1"], row.get("tol2", "")) if t]
            dts = [re.match(r"^(.*?)(?:\((M|L|S)\))?$", d).groups("") for d in row.get("datums", ()) if d]
            cells = [H] + [3 + _text_w(t) for t in tols] + [max(H, 3 + _text_w(l) + (_mod_w(m) + .5 if m else 0)) for l, m in dts]
            xs = [x0]
            for w in cells: xs.append(xs[-1] + w)
            with sh.role(f=row["symbol"], r=k + 1):
                sh.rect(xs[1] if one else x0, ry, xs[-1], ry + H, "DIM")
                for x in xs[2 if one else 1:-1]: sh.line(x, ry, x, ry + H, "DIM")
                if not one:
                    r = H * .3; sx = x0 + H / 2
                    for st in GDT_SYMBOLS[row["symbol"]]: sh.poly([(sx + r * u, cy + r * v) for u, v in st], "DIM")
                for t, xa, p in zip(tols, xs[1:], ("tolerance", "tolerance 2")): _with_mods(sh, xa + 1.5, cy, t, p=p)
                for (l, m), xa, xb in zip(dts, xs[1 + len(tols):], xs[2 + len(tols):]):
                    _with_mods(sh, (xa + xb) / 2, cy, l + (f"({m})" if m else ""), "middle", "datum")
            right = max(right, xs[-1])
        if below: sh.text(x0, y0 - GDT_TEXT - 1, below, GDT_TEXT, "start", p="below")
        sh.group(n0)
    if to:   # SolidWorks attaches the leader to the end of the frame nearer the feature
        top = y0 + (nr - .5) * H; end = (x0, top) if to[0] <= (x0 + right) / 2 else (right, top)
        sh.leader(tuple(to), end, f"GD&T {n + 1}")
    return x0, y0 - (GDT_TEXT + 1.5 if below else 0), right, y0 + nr * H

def datum_feature(sh, at, letter, to=None, n=0):
    """A datum feature symbol: the letter in a square with its lower-left corner at `at`, on a line to a filled
    triangle whose base sits on the feature at `to` (ASME Y14.5). Tagged and grouped like gdt_frame()."""
    x0, y0 = at; H = GDT_H; w = max(H, 3 + stringWidth(letter, "Helvetica", GDT_TEXT)); n0 = len(sh.items)
    with sh.role(k="gdt", n=n, f="datum"):
        sh.rect(x0, y0, x0 + w, y0 + H, "DIM")
        sh.text(x0 + w / 2, y0 + H / 2 - GDT_TEXT * .36, letter, GDT_TEXT, "middle", p="datum")
        sh.group(n0)
    if to:
        bx, by = x0 + w / 2, (y0 if to[1] < y0 else y0 + H)   # from the box side facing the feature
        tx, ty = to; L = math.hypot(tx - bx, ty - by) or 1; ux, uy = (tx - bx) / L, (ty - by) / L
        sh.poly([(bx, by), (tx - 2.6 * ux, ty - 2.6 * uy)], "DIM")
        sh.links.append(dict(at=(tx, ty), end=(bx, by), path=[(bx, by), (tx, ty)], label=f"DATUM {letter}", kind="leader"))
        px, py = -uy, ux
        for k in range(16):   # the triangle, filled with strokes 0.17 mm apart (solid at print width): apex towards the box, base on the feature
            f = k / 15; ax, ay = tx - 2.6 * ux, ty - 2.6 * uy
            sh.poly([(ax + f * (tx + 1.5 * px - ax), ay + f * (ty + 1.5 * py - ay)), (ax + f * (tx - 1.5 * px - ax), ay + f * (ty - 1.5 * py - ay))], "DIM")
        sh.poly([(tx + 1.5 * px, ty + 1.5 * py), (tx - 2.6 * ux, ty - 2.6 * uy), (tx - 1.5 * px, ty - 1.5 * py), (tx + 1.5 * px, ty + 1.5 * py)], "DIM")
    return x0, y0, x0 + w, y0 + H

def gdt(sh, items):
    """GD&T placed by hand on the sheet (app.Gdt dicts, sheet mm): feature control frames and datum feature
    symbols, drawn after the hand text edits, so those never land on them."""
    for n, g in enumerate(items):
        if g["kind"] == "datum": datum_feature(sh, g["at"], g["letter"], g.get("to"), n)
        else: gdt_frame(sh, g["at"], g["rows"], g.get("composite", False), g.get("below", ""), g.get("to"), n)

WIRE_CUT = ("WIRE CUT POCKET TOLERANCE OF", "OVERALL +0.005mm (STEEL REMOVAL)")   # the same note as a two-line callout

def title_fields(comp, meta):
    """The title block's texts: defaults, overwritten by the filled-in fields of the request's meta (app.Meta)."""
    today = datetime.date.today().strftime("%d%b%y").upper()
    m = dict(pos="", description=comp["name"].upper(), quantity="01", material="1.2344", heat="50-52 HRC", tool_number="", tool_type="PM",
             dl="A", sheet_no="S001", date=today, drawn_by="", drawn_2d="", checked_by="", approved_by="", file_name="",
             company="APTIV", revisions=[], general_tol=[])
    m.update({k: v for k, v in (meta or {}).items() if k in m and v not in ("", None, [])})
    return m

def sheet_head(sh):
    """The METRIC MOLD DESIGN box in the upper right corner."""
    sh.rect(W_SHEET - 290, H_SHEET - 42, W_SHEET - 8, H_SHEET - 8); sh.text(W_SHEET - 149, H_SHEET - 30, "METRIC MOLD DESIGN", 14, "middle", k="title block")
    sh.line(W_SHEET - 250, H_SHEET - 42, W_SHEET - 250, H_SHEET - 8); sh.text(W_SHEET - 270, H_SHEET - 28, "NA", 6, "middle", k="title block")

def build(comp, mode, meta=None, orient="auto", hidden=True, datum="model", wire_cut=False, engraving=None, custom_dims=(), repeats=True):
    """The sheet and its colour legend. meta: title-block fields (app.Meta; lengths are checked at the API,
    empty = default). datum: where 0.000 sits, a preset or per axis (see datum_origin()). wire_cut: the
    wire-cut note, as a callout fanning out to the through pockets in TOP, or in the notes when there
    are none. engraving: dict of app.Engraving, or None for no engraving table. custom_dims: [{a, b}] model
    points picked in the 3D viewer, each drawn in the view that shows it longest and flagged C1, C2 ...
    Sections belong at the main scale: when one only fits smaller, the sheet is built again one scale
    step down and that one is kept if every section then fits at the main scale and none is lost.
    repeats: False = a level dimensioned in one view is not dimensioned again in the others (Sheet.ordinates).
    # shortcut: wire cut comes from the request flag only; the colour palette has no wire-cut colour yet,
    # add one to tolerances.PALETTE (and test it here) when the colour standard defines it."""
    a = _build(comp, mode, meta, orient, hidden, datum, wire_cut, engraving, custom_dims, repeats, math.inf)
    if a[3]:
        b = _build(comp, mode, meta, orient, hidden, datum, wire_cut, engraving, custom_dims, repeats, a[2] * (1 - 1e-9))
        if not b[3] and b[4] <= a[4]: a = b
    return a[:2]

def _build(comp, mode, meta, orient, hidden, datum, wire_cut, engraving, custom_dims, repeats, cap):
    """build() with the main scale capped at cap: (sheet, legend, scale, sections drawn below it, number left out)."""
    m = title_fields(comp, meta)
    bb = bbox(comp["solid"]); B = basis(orient, bb); R, D, U = B; lo, hi = extents(bb, B)
    Wx, Dy, Hz = hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]
    VIEWS = {"FRONT": (_neg(D), R), "TOP": (U, R), "RIGHT": (R, D)}
    g = 45; fw, fh = 525 - g - 2 * BAND, 460 - g - 2 * BAND   # room left once the ordinate bands are kept free
    s = min(fw / max(Wx + Dy, 1e-6), fh / max(Hz + Dy, 1e-6), cap); s = next((x for x in SCALES if x <= s), SCALES[-1])
    x0 = 42 + BAND + (fw - (Wx + Dy) * s) / 2; y0 = 85 + BAND + (fh - (Hz + Dy) * s) / 2
    rng = {"FRONT": ((lo[0], lo[2]), (x0, y0)), "TOP": ((lo[0], lo[1]), (x0, y0 + Hz * s + g)), "RIGHT": ((lo[1], lo[2]), (x0 + Wx * s + g, y0))}
    sh = Sheet(); sh.once = None if repeats else set(); sh.rect(8, 8, W_SHEET - 8, H_SHEET - 8)
    ext, cyls, planes = analyse(comp, B, lo, hi); lv = level_info(comp, B)
    o, dsg, datum_note = datum_origin(lo, hi, datum); rel = lambda d, a: (d - o[a]) * dsg[a]   # printed value of level d
    tf = lambda v, x, y: (rng[v][1][0] + (x - rng[v][0][0]) * s, rng[v][1][1] + (y - rng[v][0][1]) * s)
    axes, vx, geo = {}, {}, {}   # geo: each view's drawn vertices on the sheet, where witness lines start
    for v, (n, xd) in VIEWS.items():
        axes[v] = (xd, _cross(n, xd)); vis, hid = project(comp, v + str(B), n, xd)
        vx[v] = tf(v, max((a for pl in vis for a, b in pl), default=0), 0)[0]   # right edge of the view
        for layer, pls in (("HIDDEN", hid), ("VISIBLE", vis)):
            if layer == "HIDDEN" and not hidden: continue  # reader asked for visible edges only
            for pl in pls: sh.poly([tf(v, a, b) for a, b in pl], layer)
        geo[v] = (np.array([q for pl in vis + hid * hidden for q in pl]).reshape(-1, 2) - rng[v][0]) * s + rng[v][1]
    (fx, fy), (tx, ty), (rx, ry) = rng["FRONT"][1], rng["TOP"][1], rng["RIGHT"][1]
    dm = {v: tf(v, o[i], o[j]) for v, (i, j) in VIEW_AXES.items()}   # the 0.000 crosshair of each view
    groups = {v: {} for v in VIEWS}
    cen = {}   # (axis, view) -> {value: [(codes, sheet centre)]}: hole centres, on the view that shows the circle
    for c in cyls:
        a = max(range(3), key=lambda i: abs(_dot(c["dir"], B[i])))
        if abs(abs(_dot(c["dir"], B[a])) - 1) > 1e-3: continue
        v = ("RIGHT", "FRONT", "TOP")[a]; xd, yd = axes[v]
        xy = tf(v, _dot(c["pos"], xd), _dot(c["pos"], yd))
        r = c["r"] * s * math.sqrt(.5)   # leader point on the circle at 45\u00b0; equal holes share one callout
        if c["kind"] != "partial":   # arcs get an R callout below
            groups[v].setdefault((*hole_dim(c, mode), hole_note(c, mode)), []).append((xy[0] + r, xy[1] + r))
        for k in range(3):
            if k != a: cen.setdefault((k, v), {}).setdefault(round(_dot(c["pos"], B[k]), 3), []).append((c["codes"], xy))
    view_of = lambda d: next((("RIGHT", "FRONT", "TOP")[a] for a in range(3) if abs(abs(_dot(d, B[a])) - 1) < 1e-3), None)
    on = lambda v, p: tf(v, _dot(p, axes[v][0]), _dot(p, axes[v][1]))   # model point -> sheet, in view v
    # radii and angles repeat a lot on molded parts: one callout per distinct value, "(TYP)" when it
    # repeats, on the view that shows it edge-on. Chamfers keep an n\u00d7 count per view, like holes.
    typ = {}
    for c in arcs(comp):
        v = view_of(c["dir"])
        if v: lab, t = dim(c["r"], c["codes"], mode, "radius"); typ.setdefault(("R" + lab, t), []).append((v, on(v, c["pt"])))
    for b in sorted(bevels(comp), key=lambda b: -b["area"]):   # largest face first: it carries the leader
        v = view_of(tuple(float(k == b["axis"]) for k in range(3)))
        if not v: continue
        if b["chamfer"]: lab, t = dim(b["legs"][0], b["codes"], mode, "edge"); groups[v].setdefault((f"CH {lab}\u00d745\u00b0", t, ""), []).append(on(v, b["pt"]))
        elif b["angle"] >= MIN_ANGLE and b["area"] >= MIN_ANGLE_AREA: typ.setdefault((f"{b['angle']:.1f}\u00b0", ("none", 0)), []).append((v, on(v, b["pt"])))
    for (label, tol), inst in typ.items():
        v, p = inst[0]; groups[v].setdefault((label + (" (TYP)" if len(inst) > 1 else ""), tol, ""), []).append(p)
    # ordinate dimensions from the 0.000 datum: every face level and hole centre. Each axis has two
    # view edges; plane levels alternate between them to halve the crowding, hole centres go to
    # the view that shows the circle, and 0.000 and the overall size appear on both.
    EDGES = {0: (("TOP", "top", ty + Dy * s, tx), ("FRONT", "bottom", fy, fx)),
             1: (("TOP", "left", tx, ty), ("RIGHT", "bottom", ry, rx)),
             2: (("FRONT", "left", fx, fy), ("RIGHT", "right", rx + Dy * s, ry))}
    for a, edges in EDGES.items():
        inner = [v for v in planes[a] if lo[a] + .005 < v < hi[a] - .005]
        for e, (v, side, edge, base) in enumerate(edges):
            vals = {round(lo[a], 3): ext[a][0], round(hi[a], 3): ext[a][1]}   # each level takes its own faces' colours only
            vals.update({d: planes[a][d] for d in inner[e::2]})
            vals.setdefault(round(o[a], 3), planes[a].get(round(o[a], 3), []))   # the 0.000 datum itself
            cens = cen.get((a, v), {})
            for d, hs in cens.items():   # a centre replaces a face level within 0.005, labelled (CEN)
                for x in [x for x in vals if abs(x - d) < .005]: vals.pop(x)
                vals[d] = [c for cs, _ in hs for c in cs]
            items, k, sg = [], int(side in ("left", "right")), 1 if side in ("top", "right") else -1
            for d, codes in vals.items():
                lab, t = DATUM if abs(d - o[a]) < 5e-4 else dim(rel(d, a), codes, mode, "face", True) if d in cens else face_dim(rel(d, a), codes, mode, lv.get((a, d)), flip=dsg[a])
                if d in cens:   # witness from the centre furthest from the edge, so it runs through every hole that shares the value, (nx)
                    xy = min((xy for _, xy in cens[d]), key=lambda q: sg * q[1 - k]); n = len(cens[d])
                    items.append((xy[k], xy[1 - k], lab + " (CEN)" + (f" ({n}x)" if n > 1 else ""), t))
                elif abs(d - o[a]) < 5e-4: items.append((dm[v][k], dm[v][1 - k], lab, t))   # from the crosshair
                else: items.append((base + (d - lo[a]) * s, None, lab, t))
            n0 = len(sh.links)
            with sh.role(v=v, a="XYZ"[a]): sh.ordinates(items, side, edge, geo[v])
            if side == "top": vx[v] = max([vx[v]] + [l["end"][0] for l in sh.links[n0:]])   # callouts start right of these labels
    for v, xy in dm.items():   # after the witness lines: its label dodges them
        with sh.role(v=v): datum_mark(sh, *xy)
    for i, c in enumerate(custom_dims, 1):   # before the callouts, so their leaders dodge the value text
        v = max(VIEWS, key=lambda v: math.dist(on(v, c["a"]), on(v, c["b"])))
        with sh.role(v=v): custom_dim(sh, on(v, c["a"]), on(v, c["b"]), i, plain(math.dist(c["a"], c["b"])))
    pk = pockets(comp, U) if wire_cut else []   # the wire-cut note points at every through pocket, like the reference
    if pk: groups["TOP"][(WIRE_CUT[0], ("note", 0), WIRE_CUT[1])] = [on("TOP", q) for q in pk]
    if not repeats:   # one callout per chamfer size: the first view keeps it, marked (TYP)
        first = {}
        for grp in groups.values():
            for k in [k for k in grp if k[0].startswith("CH ")]:
                if k[:2] in first: g, old = first[k[:2]]; g[(old[0], old[1], "(TYP)")] = g.pop(old, None) or g[(old[0], old[1], "(TYP)")]; del grp[k]
                else: first[k[:2]] = grp, k
    for v, grp in groups.items():   # leaders dodge all text
        with sh.role(v=v): callouts(sh, grp, vx[v] + (BAND if v == "RIGHT" else 0) + 6)
    secs = sections(comp, B, lo, hi, bb)
    L = max(Wx, Dy, Hz); win = min(4 * SMALL * L, DETAIL_BOX / DETAIL_SCALES[-1])   # 8% of the longest side, 4:1 must fit
    ds = detail_scale(win, s)
    wins = detail_windows(detail_targets(comp, B, lo, hi), win) if ds else []
    # isometric with colour-area leaders (right column; smaller and higher when the section is there)
    n = tuple(r - dd + u for r, dd, u in zip(R, D, U)); xd = tuple(r + dd for r, dd in zip(R, D)); N, X = _norm(n), _norm(xd); Y = _norm(_cross(N, X))
    vis, hid = project(comp, "ISO" + str(B), n, xd)
    pts = [p for pl in vis for p in pl] or [(0, 0)]
    ix0, ix1, iy0, iy1 = min(p[0] for p in pts), max(p[0] for p in pts), min(p[1] for p in pts), max(p[1] for p in pts)
    bx, by, bw, bh = (685, 395, 205, 160) if secs or wins else (685, 200, 205, 300)
    si = min(bw / max(ix1 - ix0, 1e-6), bh / max(iy1 - iy0, 1e-6)); ox = bx + (bw - (ix1 - ix0) * si) / 2; oy = by + (bh - (iy1 - iy0) * si) / 2
    it = lambda x, y: (ox + (x - ix0) * si, oy + (y - iy0) * si)
    for pl in vis: sh.poly([it(a, b) for a, b in pl], "VISIBLE")
    P0 = tuple(sum(o[a] * B[a][i] for a in range(3)) for i in range(3))
    with sh.role(v="ISO"): datum_mark(sh, *it(_dot(P0, X), _dot(P0, Y)))
    codes = sorted({c for _, c in comp["faces"] if c in PALETTE}, key=list(PALETTE).index); fp = _area_pts(comp); tg = []   # c in PALETTE: skip a colour deleted since upload
    for c in codes:
        p = PALETTE[c]; star = " *" if p[mode][0] == "sr" else ""
        for lab in [p["area"] + star] + (["KEEP SHARP"] if "SHARP" in p["remark"] else []) + (["POLISH"] if "POLISH" in p["remark"] else []):
            if fp.get(c): P = fp[c][0]; tg.append((lab, *it(_dot(P, X), _dot(P, Y))))
    # Labels sit in one left column (x=612): the iso fills x 685-890 and the border is at 906,
    # so there is no room on the right. Rows stay at least 9 mm apart, going bottom-up so they
    # never drop below the iso into the section.
    LX, last = 612, -1e9
    for lab, ax, ay in sorted(tg, key=lambda t: t[2]):
        ly = max(ay, last + 9); last = ly   # leader from the end of the label to a dot inside the face
        sh.leader((ax, ay), (LX + .62 * 3.4 * len(lab) + 1, ly + 1), lab, tip="dot"); sh.text(LX, ly, lab, 3.4, "start", k="colour tag", v="ISO")
    # colour legend, notes, title block
    tb_top = title_block(sh, m, f"{s:g}:1" if s >= 1 else f"1:{1/s:g}")
    lg0 = max(112, tb_top + 4) + 5.2 * len(codes)
    sh.text(600, lg0 + 4, f"COLOUR TOLERANCES - {mode}", 3.2, k="colour legend", p="header"); legend = []
    for i, c in enumerate(codes):
        p = PALETTE[c]; row = f"{p['name']} ({p['nx']})  {p['area']}:  {tol_text(p[mode])}  {p['remark']}".strip(); legend.append(row); sh.text(600, lg0 - 5.2 * i - 1, row, 2.5, k="colour legend")
    notes = ["UNMARKED DIMENSION REFER TO 3D", "ALL PERIPHERAL BOTTOM CORNER NEED CHAMFER 0.2-0.5",
             "# Marked dimension are with steel stock to be finished in the final adjustment", f"DATUM 0.000 = {datum_note}"]
    if wire_cut and not pk: notes.append(WIRE_CUT_NOTE)
    if not repeats: notes.append(ONCE_NOTE)
    if custom_dims: notes.append(CUSTOM_NOTE)
    if engraving: engraving_table(sh, engraving)
    sheet_head(sh)
    # sections and details go last, into whatever space the views, notes and tables left free
    boxes = [(*tf(v, lo[i], lo[j]), *tf(v, hi[i], hi[j])) for v, (i, j) in VIEW_AXES.items()]
    nb = (335, 10, 335 + 180, 14 + 5 * (len(notes) + 2))   # the notes block, with a spare line for the left-out note
    free = Free(sh, [(x0 - 2, y0 - 2, x1 + 2, y1 + 2) for x0, y0, x1, y1 in boxes] + [(bx, by, bx + bw, by + bh), nb])
    n, small = 0, []   # a section or detail that finds no room is skipped, noted, and does not use up its letter
    for sec in secs:
        with sh.role(v=f"SECTION {'ABC'[n]}-{'ABC'[n]}"): ss = draw_section(sh, free, sec, "ABC"[n], B, (lo, hi), s, (tx, ty, Wx, Dy), mode, o, dsg, (750, 300), lv, planes[2])
        if ss and ss < s - 1e-9: small.append("ABC"[n])
        n += bool(ss)
    lost = [len(secs) - n]; n = 0
    for w_ in wins:
        v = w_[0]; vis, hid = project(comp, v + str(B), *VIEWS[v])
        lines = [("HIDDEN", hid)] * hidden + [("VISIBLE", vis)]
        with sh.role(v=f"DETAIL {'DEFGH'[n]}"): n += draw_detail(sh, free, w_, "DEFGH"[n], lines, planes, o, dsg, mode, s, ds, win, lambda x, y, v=v: tf(v, x, y), lv)
    lost.append(len(wins) - n)
    if any(lost):
        notes.append(" AND ".join(f"{k} {w}{'S' * (k > 1)}" for k, w in zip(lost, ("SECTION", "DETAIL")) if k) + " NOT SHOWN: NO ROOM ON THIS SHEET")
    sh.text(335, 14 + 5 * len(notes), "NOTES:", 3.4, k="note", p="header")
    for i, t in enumerate(notes): sh.text(335, 14 + 5 * (len(notes) - 1 - i), t, 3.4 if len(t) < 70 else 2.8, k="note", **(dict(p="custom") if t == CUSTOM_NOTE else {}))
    return sh, legend, s, small, sum(lost)
