"""Draws a part the way the mold shop's own drawings do: only the measurements they show, each once.

references.json holds what was read, inside NX, from nine 3D parts and their finished `_dwg.prt` drawings: the views, the
section cuts and, for every measurement, the two places it runs between. A part is compared with all nine, in any
orientation or mirrored. The one it fits best says WHICH measurements to show and where; every VALUE is measured on the
part itself, and a measurement whose places the part does not have is left out. No fit: build() returns None and
drawing.build() makes the sheet.

Coordinates: a reference place is (u, v) in its view, in part mm: u = x . p and v = y . p, sheet = o + s * (u, v)."""
import copy, itertools, json, math, re
from decimal import Decimal, ROUND_HALF_EVEN
from pathlib import Path
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Line, GeomAbs_Plane
from OCP.gp import gp_Pnt, gp_Vec
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_FORWARD, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from reportlab.pdfbase.pdfmetrics import stringWidth
import drawing as D
from cad import bbox
from features import _cyl_groups, _span, arcs, bevels, ruling
from tolerances import FUNCTIONAL, PALETTE, tol_text

REFS = json.loads(Path(__file__).with_name("references.json").read_text(encoding="utf-8"))
FIT = 0.6        # least share of a reference's measurements the part must have, for that reference to be used
SIZE = 1.45      # most a side of the part may be longer or shorter than the reference's
EXACT = 0.001    # mm: a place of the reference is on the part
SAME = 0.0005    # mm: two levels are one
NOISE = 0.0001   # mm: closer than this to the reference's size is the same size; its digits decide which way a half is rounded
NEAR = 0.6       # mm: how far a place may have moved on a similar part; its new position is what is measured
H, HS = 3.0, 2.0   # text heights: value, stacked tolerance
TITLE = (560, 8, 906.4, 125)   # title block and revision table: a mirrored layout must stay clear of them
COUNT = re.compile(r"\s*\(\d+\s*[xX]\)")

# --- the part's places ---------------------------------------------------------------------------------------

def _turns(c, n=32):
    """Where a curved edge turns back along x, y or z (the quadrants of a circle)."""
    t0, t1 = c.FirstParameter(), c.LastParameter(); at = lambda t: (lambda p: (p.X(), p.Y(), p.Z()))(c.Value(t)); T = np.linspace(t0, t1, n + 1); P = np.array([at(t) for t in T]); out = []
    for k in range(3):
        d = np.diff(P[:, k])
        for i in np.nonzero(d[:-1] * d[1:] < -1e-14)[0]:
            lo, hi, g = T[i], T[i + 2], 1 if d[i] > 0 else -1
            for _ in range(40):
                u, w = lo + (hi - lo) / 3, hi - (hi - lo) / 3
                if g * at(u)[k] < g * at(w)[k]: lo = u
                else: hi = w
            out.append(at((lo + hi) / 2))
    return out

def geometry(comp):
    """(points, straight edges a, b, cylinder axis points and directions) of the part, as arrays; cached."""
    if "_refgeo" in comp: return comp["_refgeo"]
    pts, a, b, cen, cdir = [], [], [], [], []
    ex = TopExp_Explorer(comp["solid"], TopAbs_VERTEX)
    while ex.More(): p = BRep_Tool.Pnt_s(TopoDS.Vertex_s(ex.Current())); pts.append((p.X(), p.Y(), p.Z())); ex.Next()
    ex = TopExp_Explorer(comp["solid"], TopAbs_EDGE)
    while ex.More():
        c = BRepAdaptor_Curve(TopoDS.Edge_s(ex.Current())); ex.Next()
        if c.GetType() == GeomAbs_Line: p, q = c.Value(c.FirstParameter()), c.Value(c.LastParameter()); a.append((p.X(), p.Y(), p.Z())); b.append((q.X(), q.Y(), q.Z()))
        else: pts += _turns(c)
    faces, _, groups = _cyl_groups(comp)
    for g in groups:
        lo, hi = _span([faces[i] for i in g["faces"]], g["dir"]); d, p = np.array(g["dir"]), np.array(g["pos"])
        cen.append(p); cdir.append(d)
        for k, sg in itertools.product(range(3), (-1, 1)):   # the outline of a round face seen square to its axis
            if abs(d[k]) < 1e-6 and g["sweep"] > 1: w = p + sg * g["r"] * np.eye(3)[k]; a.append(tuple(w + lo * d)); b.append(tuple(w + hi * d))
    arr = lambda v: np.array(v, float).reshape(-1, 3)
    comp["_refgeo"] = arr(sorted(set(tuple(round(x, 6) for x in p) for p in pts))), arr(a), arr(b), arr(cen), arr(cdir)
    return comp["_refgeo"]

class Flat:
    """The part's places seen along one view: finds the real one at, or near, an expected (u, v)."""
    def __init__(s, comp, x, y):
        P, a, b, c, cd = geometry(comp); m = np.array([x, y]).T; s.p, s.a, s.b = P @ m, a @ m, b @ m
        s.c = c[np.abs(cd @ np.cross(x, y)) > 1 - 1e-6] @ m   # holes and rounds seen end-on
        d = s.b - s.a; s.long = (d ** 2).sum(1); s.d = d

    def _edge(s, q):
        """Nearest points of the straight edges to q, and how far."""
        t = np.clip(((q - s.a) * s.d).sum(1) / np.where(s.long > 1e-12, s.long, 1), 0, 1); n = s.a + t[:, None] * s.d
        return n, np.hypot(*(n - q).T)

    def exact(s, q, ax):
        """The part's own place at q, or None. What fixes the level along `ax` must be on the part: a corner, an edge square to `ax` (within
        a draft angle), or two edges that meet there. A spot somewhere along an edge that runs with `ax` fixes nothing: on a part that is a
        little different it would print the reference's size."""
        q = np.array(q, float); d = np.hypot(*(s.p - q).T); i = int(d.argmin())
        if d[i] < EXACT: return s.p[i]   # a real corner first: the reference's places are rounded
        J = []
        if len(s.a):   # straight edges through q, also made longer (by at most NEAR and their own length): a corner that a round took away
            L = np.sqrt(np.where(s.long > 1e-8, s.long, 1)); w = q - s.a; off = np.abs(w[:, 0] * s.d[:, 1] - w[:, 1] * s.d[:, 0]) / L; d = s._edge(q)[1]
            J = np.nonzero((off < EXACT) & (s.long > 1e-8) & ((d < EXACT) | (d < NEAR) & (d < L)))[0]; J = J[np.lexsort((off[J], d[J] >= EXACT))]
            for j in J:
                if abs(s.d[j, ax]) < .1 * L[j]: return s.a[j] + (w[j] @ s.d[j]) / s.long[j] * s.d[j]
        on = np.abs(s.p[:, ax] - q[ax]) < EXACT; c = s.p[on]; gap = np.abs(c[:, 1 - ax] - q[1 - ax])   # a corner on the same level
        if len(c) and gap.min() < 2: return c[gap.argmin()]
        for j, k in itertools.combinations(J[:12], 2):
            x = s.d[j, 0] * s.d[k, 1] - s.d[j, 1] * s.d[k, 0]
            if abs(x) > .01 * L[j] * L[k]:
                r = s.a[j] + ((s.a[k] - s.a[j])[0] * s.d[k, 1] - (s.a[k] - s.a[j])[1] * s.d[k, 0]) / x * s.d[j]
                if math.dist(r, q) < 2 * EXACT: return r
        if len(c) and gap.min() < 6: return c[gap.argmin()]

    def near(s, q):
        d = np.hypot(*(s.p - np.array(q)).T); i = int(d.argmin()); return s.p[i] if d[i] < NEAR else None

    def centre(s, q, ax):
        """q when it is the axis of a round face, or midway between two corners that mirror each other."""
        q = np.array(q, float)
        if len(s.c):
            i = int(np.abs(s.c[:, ax] - q[ax]).argmin())
            if abs(s.c[i, ax] - q[ax]) < EXACT: return np.array([s.c[i, ax] if k == ax else q[k] for k in (0, 1)])
        c = s.p[(np.abs(s.p[:, ax] - q[ax]) < 6) & (np.abs(s.p[:, 1 - ax] - q[1 - ax]) < 16)]; lo, hi = c[c[:, ax] < q[ax] - .05], c[c[:, ax] > q[ax] + .05]
        if not len(lo) or not len(hi): return None
        m = np.abs(lo[:, None, ax] + hi[None, :, ax] - 2 * q[ax]) + 10 * np.abs(lo[:, None, 1 - ax] - hi[None, :, 1 - ax])
        i, j = np.unravel_index(m.argmin(), m.shape)
        if m[i, j] < 2 * EXACT: r = q.copy(); r[ax] = (lo[i, ax] + hi[j, ax]) / 2; return r

    def slopes(s, q):
        """Directions (degrees, 0 to 180) of the straight edges within NEAR of q, nearest first."""
        if not len(s.a): return []
        _, d = s._edge(np.array(q, float)); on = np.nonzero((d < NEAR) & (s.long > 1e-4))[0]
        return [(math.degrees(math.atan2(s.d[i][1], s.d[i][0])) % 180, d[i]) for i in on[np.argsort(d[on])]]

# --- the reference that fits -----------------------------------------------------------------------------------

TURNS = [np.array([[sg[i] * (p[i] == j) for j in range(3)] for i in range(3)], float) for p in itertools.permutations(range(3)) for sg in itertools.product((1, -1), repeat=3)]
TURNS.sort(key=lambda g: (np.linalg.det(g) < 0, -np.trace(g)))   # as it is first, then turned, then mirrored

def _ends(lo, hi, d):
    c = [sum(p[i] * d[i] for i in range(3)) for p in itertools.product(*zip(lo, hi))]; return min(c), max(c)

def _carry(v, old, new):
    """Where v belongs when the range old becomes new: the same distance from the nearer end."""
    return new[0] + (v - old[0]) if v - old[0] <= old[1] - v else new[1] - (old[1] - v)

def mirrored(ref):
    """The reference's sheet seen in a mirror: left and right change places."""
    r = copy.deepcopy(ref); x = [b for v in r["views"] for b in v["box"][::2]] + [d["at"][0] for d in r["dims"]]; c = min(x) + max(x)
    for v in r["views"]:
        v["x"] = [-k for k in v["x"]]; v["o"][0] = c - v["o"][0]; b = v["box"]; v["box"] = [c - b[2], b[1], c - b[0], b[3]]
        if v.get("cut"): v["cut"] = [[-p[0], p[1]] for p in v["cut"]]
    for d in r["dims"]: d["at"][0] = c - d["at"][0]; d["p"] = [[-p[0], p[1]] for p in d["p"]]; d["rot"] = d["rot"] if d["rot"] in (0, 90) else -d["rot"]
    for l in r["labels"]: l["at"][0] = c - l["at"][0]; l["leads"] = [[i, -u, v] for i, u, v in l["leads"]]
    hit = lambda b: b[0] < TITLE[2] and b[2] > TITLE[0] and b[1] < TITLE[3] and b[3] > TITLE[1]
    return None if any(hit(v["box"]) for v in r["views"]) or any(hit(d["at"] * 2) for d in r["dims"]) else r

def fitted(ref, G, lo, hi):
    """The reference turned by G, its views and texts moved to suit the part's size. Each view keeps its old and new range."""
    r = copy.deepcopy(ref); shift = []
    for v in r["views"]:
        old = [_ends(ref["lo"], ref["hi"], v[k]) for k in "xy"]; v["x"], v["y"] = [[float(round(t, 9)) + 0.0 for t in G @ np.array(v[k])] for k in "xy"]
        new = [_ends(lo, hi, v[k]) for k in "xy"]; o, s = v["o"], v["s"]; v["was"] = dict(o=list(o), old=old, new=new)
        if v["kind"] == "detail":   # its window stays on the sheet and shows the same corner of the part
            for k in (0, 1): m = ((v["box"][k] + v["box"][k + 2]) / 2 - o[k]) / s; o[k] += s * (m - _carry(m, old[k], new[k]))
        else:
            for k in (0, 1): o[k] += s * (sum(old[k]) - sum(new[k])) / 2
    P = r["views"]
    for v in P:
        if v.get("cut"): w = P[v["parent"]]["was"]; v["cut"] = [[_carry(p[k], w["old"][k], w["new"][k]) for k in (0, 1)] for p in v["cut"]]
    return r

def place(v, p):
    """The reference place p of view v, carried to the part: the likely spots, best first."""
    w = v["was"]; out = [[], []]
    for k in (0, 1):
        (a, b), (c, d) = w["old"][k], w["new"][k]; q = [c + p[k] - a, d - (b - p[k])]
        out[k] = q if p[k] - a <= b - p[k] else q[::-1]
    return sorted(itertools.product((0, 1), repeat=2), key=sum) and [(out[0][i], out[1][j]) for i, j in ((0, 0), (0, 1), (1, 0), (1, 1))]

def anchor(f, v, p, ax, cen=False, loose=False):
    """A measurement's end on the part: (point, True when it is where the reference has it), or None."""
    w = v["was"]
    for q in place(v, p):
        for k in (0, 1):   # the part's own outer faces are always there
            for end, new in zip(w["old"][k], w["new"][k]):
                if k == ax and abs(p[k] - end) < EXACT and not cen: return np.array([new if i == k else q[i] for i in (0, 1)]), True
        r = f.centre(q, ax) if cen else None
        if r is None: r = f.exact(q, ax)
        if r is not None: return r, True
    if loose and not cen:
        r = f.near(place(v, p)[0])
        if r is not None: return r, False

def resolve(comp, r, loose=True, misses=None):
    """The reference's measurements as this part has them: [dict(..., q = ends on the part, val = measured, ok = same place)],
    None for each one the part does not have. With `misses`, None as soon as more than that many are not where expected."""
    flat, out, bad = {}, [], 0
    for d in r["dims"]:
        v = r["views"][d["v"]]; key = (*v["x"], *v["y"])
        if key not in flat: flat[key] = Flat(comp, np.array(v["x"]), np.array(v["y"]))
        f = flat[key]; got = None
        if d["k"] in ("ord", "lin"):
            ax = d["ax"]; a = anchor(f, v, d["p"][0], ax, "cen" in d and d["k"] == "lin", loose); b = anchor(f, v, d["p"][1], ax, "cen" in d, loose)
            if a and b:
                val = abs(b[0][ax] - a[0][ax])
                if d["k"] == "ord" and d["val"] == 0 or val > .005 and (d["val"] == 0) == (val < .005): got = dict(d, q=[a[0], b[0]], val=val, ok=a[1] and b[1])
        elif d["k"] == "ang": got = _angle(f, v, d)
        else: got = _round_or_chamfer(comp, v, d, loose)
        if got and abs(got["val"] - d["val"]) < NOISE: got["val"] = d["val"]
        out.append(got); bad += bool(d["val"]) and not (got and got["ok"])
        if misses is not None and bad > misses: return None
    return out

def _angle(f, v, d):
    q = [place(v, p)[0] for p in d["p"]]; one, two = f.slopes(q[0]), f.slopes(q[-1]); best = None
    for (a, da), (b, db) in itertools.product(one, two + [(0.0, NEAR), (90.0, NEAR)]):
        t = abs(a - b); t = min(t, 180 - t)
        for w in (t, 180 - t):
            e = abs(w - d["val"]); m = (e > .02, e if e > .02 else 0, da + db)
            if e < max(.02, .2 * d["val"]) and w > .05 and (best is None or m < best[0]): best = m, w
    return best and dict(d, q=[np.array(q[0])], val=best[1], ok=not best[0][0])

def _round_or_chamfer(comp, v, d, loose):
    n = np.cross(v["x"], v["y"]); m = np.array([v["x"], v["y"]]); q = np.array(place(v, d["p"][0])[0]); best = None
    if d["k"] == "cha": items = [(c["legs"], np.eye(3)[c["axis"]], c["pt"]) for c in bevels(comp) if abs(c["angle"] - 45) < .5]
    else: items = [((c["r"],), c["dir"], c["pt"]) for c in (arcs(comp) if d["k"] == "rad" else _full(comp))]
    want = d["val"] / 2 if d["k"] == "dia" else d["val"]
    for n_, (sizes, axis, pt) in enumerate(items):
        if abs(abs(np.dot(axis, n)) - 1) > 1e-3: continue
        e = min(abs(s - want) for s in sizes); size = min(sizes, key=lambda s: abs(s - want)); c = m @ np.array(pt); far = math.dist(c, q)
        if e > .003 and not (loose and e < .5 * want and far < 2): continue
        if best is None or (e > .003, far) < best[0]: best = (e > .003, far), size, c, n_
    return best and dict(d, q=[best[2]], val=best[1] * (2 if d["k"] == "dia" else 1), ok=not best[0][0], n=best[3])

def _full(comp):
    faces, _, groups = _cyl_groups(comp)
    return [dict(r=g["r"], dir=g["dir"], pt=tuple(p + (0 if k == max(range(3), key=lambda i: abs(g["dir"][i])) else g["r"] * .5 ** .5) for k, p in enumerate(g["pos"]))) for g in groups if g["sweep"] > 6.2]

def match(comp):
    """The reference this part fits, turned and sized to it: (reference, measurements, share found where expected, same part?) or None."""
    if "_ref" in comp: return comp["_ref"]
    bb = comp["_refbox"] = bbox(comp["solid"]); lo, hi = bb[:3], bb[3:]; size = np.array(hi) - lo; best = None
    for ref in sorted(REFS, key=lambda f: (f["faces"] != len(comp["faces"]), np.abs(np.sort(np.array(f["hi"]) - f["lo"]) - np.sort(size)).max())):   # the likeliest first
        was = np.array(ref["hi"]) - ref["lo"]
        for G in TURNS:
            g = np.abs(G) @ was
            if (np.maximum(g, size) / np.maximum(np.minimum(g, size), 1e-6)).max() > SIZE: continue
            src = ref if np.linalg.det(G) > 0 else mirrored(ref)
            if src is None: continue
            r = fitted(src, G, lo, hi); n = sum(d["val"] != 0 for d in r["dims"]); dims = resolve(comp, r, loose=False, misses=n * (1 - (best[2] if best else FIT)) + 1e-6)
            if dims is None: continue
            real = [x for x, d in zip(dims, r["dims"]) if d["val"]]; share = sum(x is not None and x["ok"] for x in real) / len(real)
            if best is None or share > best[2] + 1e-9: best = r, dims, share, ref["faces"] == len(comp["faces"]) and np.abs(g - size).max() < EXACT and share == 1
        if best and best[3]: break   # the very part
    if best and best[2] >= FIT:
        if not best[3]: best = best[0], resolve(comp, best[0]), *best[2:]
        comp["_ref"] = best
    else: comp["_ref"] = None
    return comp["_ref"]

def once(r, dims):
    """The measurements to draw, none twice: two that run between the same two levels of the part along one axis are one (so are two of
    one radius or chamfer size seen from the same side), unless both carry a tolerance and these differ. The one with a tolerance
    stays, else the first. 0.00 stays in every view, beside what is measured from it."""
    keep = []; big = lambda x: max(range(3), key=lambda i: abs(x[i]))
    def what(d):
        v = r["views"][d["v"]]
        if d["k"] in ("ord", "lin"): x = v["xy"[d["ax"]]]; a = big(x); return ("length", a), sorted((1 if x[a] > 0 else -1) * float(q[d["ax"]]) for q in d["q"])
        return (d["k"], label(d), big(np.cross(v["x"], v["y"])), d.get("post") if d["k"] == "ang" else ""), [float(t) for t in d["q"][0]] if d["k"] == "ang" else []
    alike = lambda a, b: a["k"] == b["k"] == "ord" and a["v"] == b["v"] and label(a) == label(b) and a.get("tol") == b.get("tol")   # the two ends of a draft that print the same
    for d in (d for d in dims if d):
        if d["k"] == "ord" and d["val"] < SAME: keep.append((None, [], d)); continue
        k, at = what(d); t = d.get("tol"); old = [x for x in keep if x[0] == k and (all(abs(i - j) < SAME for i, j in zip(x[1], at)) or alike(x[2], d) and all(abs(i - j) < 10 ** -d["dec"] for i, j in zip(x[1], at)))]
        if any(x[2].get("tol") == t for x in old) or not t and old: continue
        drop = {id(x) for x in old if not x[2].get("tol")}; keep = [x for x in keep if id(x) not in drop] + [(k, at, d)]
    keep = [d for *_, d in keep]; used = {d["v"] for d in keep if d["k"] == "ord" and d["val"] >= SAME}   # a view with no level left needs no 0.00
    return [d for d in keep if d["k"] != "ord" or d["val"] >= SAME or d["v"] in used]

# --- drawing -----------------------------------------------------------------------------------------------------

def label(d):
    """The measured value with the reference's number of decimals, rounded as NX does (half to even)."""
    t = str(Decimal(str(round(float(d["val"]), 5))).quantize(Decimal(1).scaleb(-d["dec"]), ROUND_HALF_EVEN))
    return {"rad": "R", "dia": "Ø", "cha": "CH "}.get(d["k"], "Ø" if "dia" in d else "") + t + {"cha": "×45°", "ang": "°"}.get(d["k"], "")

def _walls(comp):
    """Per face: (outward normal, a point, corners) of a flat one, ("round", axis, point, radius) of a cylinder, None for another; geometry only, cached."""
    if "_refwalls" not in comp:
        out = []
        for f, _ in comp["faces"]:
            sf = BRepAdaptor_Surface(f); P = []; ex = TopExp_Explorer(f, TopAbs_VERTEX)
            while ex.More(): p = BRep_Tool.Pnt_s(TopoDS.Vertex_s(ex.Current())); P.append((p.X(), p.Y(), p.Z())); ex.Next()
            if sf.GetType() == GeomAbs_Plane:
                pl = sf.Plane(); d, p = pl.Axis().Direction(), pl.Location(); n = np.array([d.X(), d.Y(), d.Z()])
                out.append((n if (f.Orientation() == TopAbs_FORWARD) == bool(pl.Direct()) else -n, np.array([p.X(), p.Y(), p.Z()]), np.array(P, float).reshape(-1, 3)))
            elif sf.GetType() == GeomAbs_Cylinder: c = sf.Cylinder(); d, p = c.Axis().Direction(), c.Location(); out.append(("round", np.array([d.X(), d.Y(), d.Z()]), np.array([p.X(), p.Y(), p.Z()]), c.Radius()))
            else: out.append(None)
        comp["_refwalls"] = out
    return comp["_refwalls"]

def touched(comp, v, q, ax):
    """The faces a measurement ends on at q in view v: {(colour key or None, +1 or -1: the side its steel is not on)}. Flat faces square to the
    measurement (up to a draft), at q's level, that reach q; only the ones painted by hand when there are any."""
    m = np.array([v["x"], v["y"]]); q = np.array(q, float); ids, side = [], []
    for i, w in enumerate(_walls(comp)):
        if not w or w[0] is None or isinstance(w[0], str): continue
        n = m @ w[0]
        if abs(n[ax]) < .98 or not len(w[2]): continue
        P = w[2] @ m.T; near = np.hypot(*(P - q).T).min() < 2 * EXACT
        level = np.hypot(*n) > 1 - 1e-6 and abs((m @ w[1] - q) @ n) < 2 * EXACT and P[:, 1 - ax].min() - NEAR < q[1 - ax] < P[:, 1 - ax].max() + NEAR
        if near or level: ids.append(i); side.append(1 if n[ax] > 0 else -1)
    on = ruling(comp, ids); return {(comp["faces"][i][1], s) for i, s in zip(ids, side) if i in on}

def limit(comp, r, d, mode):
    """[upper, lower] of a measurement in mm, or None. The colour table decides where a functional colour is measured: each end takes the
    tightest rule of its faces, the size the looser of its two ends (between a fitting face and a non-functional one the general tolerance
    is enough). Elsewhere (no functional colour, a "see 2D drawing" colour, hole centres and diameters) it is the reference's own."""
    own = d.get("tol")
    if "ref" in d or d["k"] in ("ang", "cha", "dia") or "dia" in d or d["k"] == "ord" and d["val"] < SAME: return own
    v = r["views"][d["v"]]; rules = lambda codes: [PALETTE[c][mode] for c in codes if c in PALETTE and c in FUNCTIONAL and PALETTE[c][mode][0] != "ref"]
    side = own and (own[0] == 0) != (own[1] == 0)   # the reference says which way
    if d["k"] == "rad": ends = [rules(arcs(comp)[d["n"]]["codes"])]; grow = own[0] > 0 if side else True
    else:
        far = touched(comp, v, d["q"][1], d["ax"]); ends = [rules(c for c, _ in far)]; way = 1 if d["q"][1][d["ax"]] > d["q"][0][d["ax"]] else -1
        if d["k"] == "lin": ends.append(rules(c for c, _ in touched(comp, v, d["q"][0], d["ax"])))
        grow = own[0] > 0 if side else {s for _, s in far} == {-way}   # steel taken off the face makes the size bigger
    if not all(ends): return own
    kind, t = max((min(e, key=lambda x: x[1]) for e in ends), key=lambda x: x[1])
    return [t, -t] if kind == "pm" and d["k"] != "rad" else [t, 0] if grow else [0, -t]

def printed(d, tol, same):
    """What stands around a value: (before, after, below, decimals); the number of decimals is at least its tolerance's."""
    note = lambda t: (t if same else COUNT.sub("", t)).strip()
    return note(d.get("pre", "")), note(d.get("post", "")), note(d.get("below", "")), max([d["dec"]] + [min(3, len(f"{abs(t):.4f}".rstrip("0").partition(".")[2])) for t in tol or ()])

def placed(comp):
    """Where the part's own file sits in the sheet's axes: 3 rows of (rotation, shift)."""
    t = comp.get("align"); return [[float(t.Value(i, j)) if t else float(i == j) for j in range(1, 5)] for i in range(1, 4)]

def draw_text(sh, d, at, rot, tol, same):
    """One measurement label centred on `at`: [prefix] value [+/- stack] [note] [*], and its second line. Returns its half length."""
    W = lambda t, h: stringWidth(t, "Helvetica", h); pre, post, below, dec = printed(d, tol, same); d = dict(d, dec=dec); value = label(d); star = "*" in post + below
    if d["k"] != "cha" and re.match(r"CH\b", pre, re.I): value, pre, post = "CH " + value + "×45°", "", post.replace("×45°", "").replace("x45°", "").strip()
    if "ref" in d: value = f"({value})"
    post = post.replace("*", "").strip(); below = below.replace("*", "").strip(); f = lambda x: f"{x:+g}" if x else "0"
    parts = [(pre + " ", H, "prefix", 0)] if pre else []
    parts.append((value, H, "value", 0))
    stack = [f(t) for t in tol] if tol else []; ws = max((W(t, HS) for t in stack), default=0)
    tail = [(" " + post, H, "note", 0)] * bool(post) + [(" *", H, "star", 0)] * star
    total = sum(W(t, h) for t, h, *_ in parts + tail) + (ws + 1 if stack else 0); c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    G = lambda u, w: (at[0] + u * c - w * s, at[1] + u * s + w * c); u = -total / 2; w0 = -H * .36; n0 = len(sh.items)
    for t, h, p, _ in parts: sh.text(*G(u, w0), t.rstrip(), h, "start", rot, p=p); u += W(t, h)
    for t, w, p in zip(stack or ("", ""), (.25, -.25 - HS * .75), ("upper", "lower")): sh.text(*G(u + 1, w), t, HS, "start", rot, p=p)   # empty without a tolerance: hand edits find their text by number, also after a colour got one
    u += (ws + 1) * bool(stack)
    for t, h, p, _ in tail: sh.text(*G(u + W(" ", h), w0), t.strip(), h, "start", rot, p=p); u += W(t, h)
    if below: sh.text(*G(0, w0 - H * 1.45), below, H, "middle", rot, p="note" if not post else "below")
    sh.group(n0); return total / 2

def ordinate(sh, q, at, ax, half):
    """Witness line from the feature q to the label at `at`, with a jog where the label is not level with it."""
    P = (lambda u, w: (u, w)) if ax == 0 else (lambda u, w: (w, u)); (u, w), (tu, tw) = (q, at) if ax == 0 else (q[::-1], at[::-1])
    g = 1 if tw > w else -1; end = tw - g * (half + 1); jog = min(max(4, abs(tu - u) * .58), 12)
    if g * (end - w) < 1: return   # the label sits on its feature
    k = max(g * (end - w) - 3 - jog, min(1.0, g * (end - w))) * g + w
    path = [P(u, w + g * min(1, abs(k - w))), P(u, k), P(tu, end - g * min(3, abs(end - k))), P(tu, end)] if abs(tu - u) > .3 else [P(u, w + g), P(u, end)]
    n = len(sh.items); sh.poly(path, "DIM_WITNESS"); sh.links.append(dict(at=tuple(q), end=path[-1], path=path, label="", kind="ordinate"))
    if len(path) == 2: path = [path[0], path[1], path[1]]
    sh.lead(sh.ngroups, n, path, 2 if len(path) == 4 else 1)

def linear(sh, a, b, at, ax, half, along):
    """Dimension line level with its label, extension lines to both features; the line opens where the label sits on it."""
    P = (lambda u, w: (u, w)) if ax == 0 else (lambda u, w: (w, u)); k = 1 - ax; w = at[k]; u0, u1 = sorted((a[ax], b[ax]))
    for p in (a, b):
        g = 1 if w > p[k] else -1
        if abs(w - p[k]) > 1.5: sh.poly([P(p[ax], p[k] + g), P(p[ax], w + g * 1.5)], "DIM_WITNESS")
    L = min(3.0, (u1 - u0) / 3); t = at[ax]; h = half + 1.2 if along else H * .9; out = u1 - u0 < 8
    if out: L = 2.2
    for u, g in ((u0, -1), (u1, 1)):   # arrows inside, or pointing in from outside when there is no room
        g = -g if out else g; sh.arrow(*P(u, w), *P(g, 0), L=L, w=.7)
        if out: sh.poly([P(u, w), P(u - g * 5, w)], "DIM")
    lo, hi = min(u0, t), max(u1, t)
    for x, y in ((lo, min(t - h, hi)), (max(t + h, lo), hi)):
        if y - x > .2: sh.poly([P(x, w), P(y, w)], "DIM")

def cut_solid(comp, r, v):
    """The part with everything in front of the section's cutting line removed, and the levels of the cut along the line of sight."""
    top = r["views"][v["parent"]]; X, Y = np.array(top["x"]), np.array(top["y"]); N = np.cross(X, Y); n = np.cross(v["x"], v["y"])
    e = np.array([n @ X, n @ Y]); c = [np.array(p) for p in v["cut"]]; far = 1000.0
    c[0] = c[0] + far * (c[0] - c[1]) / np.hypot(*(c[0] - c[1])); c[-1] = c[-1] + far * (c[-1] - c[-2]) / np.hypot(*(c[-1] - c[-2]))
    base = comp["_mid"] @ N - far; poly = BRepBuilderAPI_MakePolygon()
    for p in c + [c[-1] + far * e, c[0] + far * e]: poly.Add(gp_Pnt(*(float(t) for t in p[0] * X + p[1] * Y + base * N)))
    poly.Close(); tool = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(poly.Wire()).Face(), gp_Vec(*(float(t) for t in 2 * far * N))).Shape()
    levels = {round(float(p @ e), 4) for p, q in zip(v["cut"], v["cut"][1:]) if abs((np.array(q) - p) @ e) < 1e-6}
    return BRepAlgoAPI_Cut(comp["solid"], tool).Shape(), n, levels

def section(comp, r, v):
    """(visible lines, boundary segments of the cut faces) of a section view, in view coordinates; cached."""
    key = ("_refsec", v["letter"])
    if key not in comp:
        solid, n, levels = cut_solid(comp, r, v); vis, _ = D.project(comp, f"REF{v['x']}{v['y']}{v['letter']}", n, v["x"], solid); segs = []
        ex = TopExp_Explorer(solid, TopAbs_FACE)
        while ex.More():
            f = TopoDS.Face_s(ex.Current()); ex.Next(); sf = BRepAdaptor_Surface(f)
            if sf.GetType() != GeomAbs_Plane: continue
            pl = sf.Plane(); m, p = pl.Axis().Direction(), pl.Location()
            if abs(abs(np.dot((m.X(), m.Y(), m.Z()), n)) - 1) > 1e-6 or min(abs(np.dot((p.X(), p.Y(), p.Z()), n) - l) for l in levels) > 1e-3: continue
            for e in D._edges(f): e2 = [(D._dot(q, v["x"]), D._dot(q, v["y"])) for q in e]; segs += list(zip(e2, e2[1:]))
        comp[key] = vis, segs
    return comp[key]

def cross(sh, x, y):
    sh.line(x - 3, y, x + 3, y, "DIM"); sh.line(x, y - 3, x, y + 3, "DIM")

def names(r):
    """A view's name on the sheet: TOP, SIDE 1 ..., SECTION A-A, DETAIL D, ISO."""
    out, n = [], 0
    for i, v in enumerate(r["views"]):
        if v["kind"] == "main": out.append("TOP" if i == 0 else f"SIDE {(n := n + 1)}")
        else: out.append({"iso": "ISO", "section": f"SECTION {v.get('letter')}-{v.get('letter')}", "detail": f"DETAIL {v.get('letter')}"}[v["kind"]])
    return out

SCALE = lambda s: f"{s:g}:1" if s >= 1 else f"1:{1 / s:g}"

def build(comp, mode, meta=None, hidden=True, wire_cut=False, engraving=None, custom_dims=()):
    """(sheet, colour legend) for a part that fits a reference, else None. Options as in drawing.build()."""
    got = match(comp)
    if not got: return None
    r, dims, share, same = got; bb = comp.get("_refbox") or bbox(comp["solid"]); comp["_mid"] = np.array([(bb[i] + bb[i + 3]) / 2 for i in range(3)])
    shown = once(r, dims); sh = D.Sheet(); sh.rect(8, 8, D.W_SHEET - 8, D.H_SHEET - 8); name = names(r); views = r["views"]
    on = lambda v, q: (v["o"][0] + v["s"] * float(q[0]), v["o"][1] + v["s"] * float(q[1])); flat = lambda v, p: (D._dot(p, v["x"]), D._dot(p, v["y"]))
    zero = origin(views, shown, bb); used, boxes = {d["v"] for d in shown}, []; real = sh.model = dict(place=placed(comp), views=[], dims=[])
    for i, v in enumerate(views):
        n = D._cross(v["x"], v["y"]); T = lambda q, v=v: on(v, q); n0 = len(sh.items)
        if v["kind"] == "detail":
            if i not in used: continue   # nothing of it is on this part
            vis, hid = D.project(comp, f"REF{v['x']}{v['y']}", n, v["x"])
            for layer, pls in (("HIDDEN", hid if hidden else []), ("VISIBLE", vis)):
                for seg in D._clip([[T(q) for q in pl] for pl in pls], *v["box"]): sh.poly(seg, layer)
            box = v["box"]; tl = box[1] - 9; n1 = len(sh.items); sh.text((box[0] + box[2]) / 2, tl, name[i], 4, "middle", k="view title", v=name[i])
            sh.text((box[0] + box[2]) / 2, tl - 5, f"SCALE {SCALE(v['s'])}", 3.4, "middle", k="view title", v=name[i])
            p = views[0]; c = [((box[k] + box[k + 2]) / 2 - v["o"][k]) / v["s"] for k in (0, 1)]; x, y = on(p, c); w = max(3, math.dist(box[:2], box[2:]) / v["s"] * p["s"] / 2)
            sh.poly([(x + w * math.cos(t * math.pi / 24), y + w * math.sin(t * math.pi / 24)) for t in range(49)], "DIM"); v["mark"] = x, y, w
        else:
            if v["kind"] == "section":
                vis, segs = section(comp, r, v); hid = []
                for seg in D.hatch([(T(a), T(b)) for a, b in segs], D.HATCH_PITCH): sh.poly(seg, "HATCH")
            else: vis, hid = D.project(comp, f"REF{v['x']}{v['y']}", n, v["x"])
            for layer, pls in (("HIDDEN", hid if hidden and i == 0 else []), ("VISIBLE", vis)):
                for pl in pls: sh.poly([T(q) for q in pl], layer)
            a, b = zip(*v["was"]["new"]); box = (*T(a), *T(b)); n1 = len(sh.items)
            if v["kind"] == "section": sh.text((box[0] + box[2]) / 2, box[1] - 17, name[i], 4, "middle", k="view title", v=name[i]); cutting_line(sh, r, v, on, name)
        boxes.append(box); real["views"].append(dict({k: v[k] for k in ("kind", "x", "y", "s", "cut", "parent", "letter") if k in v}, id=i, o=[float(t) for t in v["o"]], box=[float(t) for t in box],
                                                     name=name[i], hidden=bool(hidden and i == 0), items=[(n0, n1)]))
        if zero is not None and v["kind"] in ("main", "section", "iso"): cross(sh, *T(flat(v, zero)))
    drawn = [(d, name[d["v"]], views[d["v"]]) for d in shown]
    spot = {}
    for d, vn, v in drawn:   # labels first: leaders are routed round all of them
        w = v["was"]; at = []
        for k in (0, 1):   # a label beside the view stays that far from it when the part is longer or shorter
            old, new = ([o + v["s"] * e for e in w[n][k]] for o, n in ((w["o"][k], "old"), (v["o"][k], "new")))
            at.append(d["at"][k] if v["kind"] == "detail" else _carry(d["at"][k], old, new))
        if d["k"] == "ord" and d["ax"] == 0 and TITLE[0] < at[0] < TITLE[2]: at[1] = max(at[1], TITLE[3] + 12)
        rot = next((t for t in (0, 90) if abs(d["rot"] - t) < 9), (d["rot"] + 90) % 180 - 90); tol = limit(comp, r, d, mode)
        a = "XYZ"[max(range(3), key=lambda i: abs(v["xy"[d["ax"]]][i]))] if "ax" in d else None
        n0 = len(sh.items)
        with sh.role(k={"ord": "ordinate", "lin": "dimension"}.get(d["k"], "callout"), v=vn, **({"a": a} if a else {})): spot[id(d)] = at, rot, draw_text(sh, d, at, rot, tol, same), sh.ngroups, n0, sh.items[n0:], printed(d, tol, same), tol
    for d, vn, v in drawn:
        at, rot, half, g, n0, was, (pre, post, below, dec), tol = spot[id(d)]; m0 = len(sh.items); q = [on(v, p) for p in d["q"]]; last, sh.ngroups = sh.ngroups, g   # the lines belong to this label
        if d["k"] == "ord": ordinate(sh, q[1], at, d["ax"], half if rot == (90 if d["ax"] == 0 else 0) else H)
        elif d["k"] == "lin": linear(sh, *q, at, d["ax"], half, rot == (90 if d["ax"] else 0))
        else:
            c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot)); g_ = 1 if (q[0][0] - at[0]) * c + (q[0][1] - at[1]) * s > 0 else -1
            sh.leader(q[0], (at[0] + g_ * (half + 1) * c, at[1] + g_ * (half + 1) * s), label(d))
        sh.ngroups = last; real["dims"].append(dict({k: d[k] for k in ("k", "ax") if k in d}, view=d["v"], q=[[float(t) for t in p] for p in d["q"]], val=float(d["val"]), dec=dec, at=[float(t) for t in at], rot=float(rot), half=float(half), tol=tol,
            pre=pre, post=post, below=below, ref="ref" in d, dia="dia" in d, cen="cen" in d, label=label(d), number=re.search(r"[0-9.]+", label(dict(d, dec=dec)))[0], was=(n0, was), items=[(n0, n0 + len(was)), (m0, len(sh.items))]))
    labels(sh, r, on, same)
    for i, v in enumerate(views):
        if "mark" in v:
            x, y, w = v["mark"]; k = .7071 * w
            with sh.role(k="detail mark", v="TOP"): sh.label([(x + a * (k + t), y + b * (k + t), "start" if a > 0 else "end") for t in (1.5, 5, 9) for a, b in ((1, 1), (-1, 1), (1, -1), (-1, -1))], v["letter"], 4)
    model = lambda v, p: on(v, flat(v, p)); mains = [i for i, v in enumerate(views) if v["kind"] == "main"]
    for i, c in enumerate(custom_dims, 1):
        k = max(mains, key=lambda k: math.dist(flat(views[k], c["a"]), flat(views[k], c["b"])))
        with sh.role(v=name[k]): D.custom_dim(sh, model(views[k], c["a"]), model(views[k], c["b"]), i, D.plain(math.dist(c["a"], c["b"])))
    return finish(sh, comp, r, mode, meta, SCALE(views[0]["s"]), boxes, len([d for d in dims if d is None]), [label(d) for d in shown if not d["ok"]], same, wire_cut, engraving, custom_dims)

def origin(views, shown, bb):
    """The part's 0.00 corner, each coordinate from the views that measure along it; None without any."""
    at = {}
    for d in shown:
        if d["k"] == "ord": x = views[d["v"]]["xy"[d["ax"]]]; a = max(range(3), key=lambda i: abs(x[i])); at.setdefault(a, float(d["q"][0][d["ax"]]) * x[a])
    return [at.get(a, bb[a]) for a in range(3)] if at else None

def cutting_line(sh, r, v, on, name):
    top = r["views"][v["parent"]]; pts = [on(top, p) for p in v["cut"]]; n = -np.cross(v["x"], v["y"]); e = (float(n @ np.array(top["x"])), float(n @ np.array(top["y"])))
    sh.poly(pts, "CHAIN")
    for x, y in (pts[0], pts[-1]):
        sh.poly([(x, y), (x + 6 * e[0], y + 6 * e[1])], "DIM"); sh.arrow(x + 6 * e[0], y + 6 * e[1], *e, 2.5, .9)
        sh.text(x + 9 * e[0], y + 9 * e[1] - 1.4, v["letter"], 4, "middle", k="section mark", v=name[v["parent"]])

def labels(sh, r, on, same):
    """The reference's area labels (PART AREA, KEEP SHARP ...) and their leaders; one with a number in it only on the very part it was made for."""
    for l in r["labels"]:
        if not same and re.search(r"\d", " ".join(l["t"])): continue
        x, y = l["at"]; w = max(stringWidth(t, "Helvetica", H) for t in l["t"])
        ends = [on(r["views"][i], [_carry(p[k], r["views"][i]["was"]["old"][k], r["views"][i]["was"]["new"][k]) for k in (0, 1)]) for i, *p in l["leads"]]
        left = sum(q[0] for q in ends) / max(1, len(ends)) < x + w / 2   # all leaders start on the side most of them go to
        for i, t in enumerate(l["t"]): sh.text(x, y - 4.5 * i, t, H, "start", k="colour tag", v="ISO")
        for q in ends:
            e = (x - 1 if left else x + w + 1, y + 1); sh.poly([e, q], "DIM"); L = math.dist(e, q) or 1; sh.arrow(*q, (q[0] - e[0]) / L, (q[1] - e[1]) / L, 2, .6)

def finish(sh, comp, r, mode, meta, scale, boxes, lost, moved, same, wire_cut, engraving, custom_dims):
    """Title block, notes, colour legend and engraving table."""
    m = D.title_fields(comp, meta); top = D.title_block(sh, m, scale); D.sheet_head(sh)
    notes = ["UNMARKED DIMENSION REFER TO 3D", "ALL PERIPHERAL BOTTOM CORNER NEED CHAMFER 0.2-0.5"]
    more = ["* Marked dimension are with steel stock to be finished in the final adjustment"]
    if not same: more.append(f"MEASUREMENTS CHOSEN AS ON {r['name'].upper()}" + (f": {lost} OF THEM NOT ON THIS PART" if lost else ""))
    if moved: more.append("CHECK, TAKEN AT THE NEAREST CORNER: " + ", ".join(moved[:12]) + (f" AND {len(moved) - 12} MORE" if len(moved) > 12 else ""))
    if wire_cut and not any("WIRE CUT" in t for l in r["labels"] for t in l["t"]): more.append(D.WIRE_CUT_NOTE)
    if custom_dims: more.append(D.CUSTOM_NOTE)
    sh.text(12, 10 + 3.8 * len(notes), "NOTES:", 2.6, k="note", p="header")
    for i, t in enumerate(notes): sh.text(12, 10 + 3.8 * (len(notes) - 1 - i), t, 2.6, k="note")
    for i, t in enumerate(more): sh.text(425, 10 + 3.8 * (len(more) - 1 - i), t, 2.4, k="note", **(dict(p="custom") if t == D.CUSTOM_NOTE else {}))
    codes = sorted({c for _, c in comp["faces"] if c in PALETTE}, key=list(PALETTE).index); legend = []
    for c in codes: p = PALETTE[c]; legend.append(f"{p['name']} ({p['nx']})  {p['area']}:  {tol_text(p[mode])}  {p['remark']}".strip())
    free = D.Free(sh, [(b[0] - 2, b[1] - 2, b[2] + 2, b[3] + 2) for b in boxes]); head = f"COLOUR TOLERANCES - {mode}"
    w = max([stringWidth(t, "Helvetica", 2.5) for t in legend] + [stringWidth(head, "Helvetica", 3.2)]); h = 5.2 * len(legend) + 5
    x, y = free.find(w + 12, h + 8, (600, top + 25)) or (600, top + 4); x, y = x + 4, y + 4
    sh.text(x + 2, y + h - 4, head, 3.2, k="colour legend", p="header")
    for i, t in enumerate(legend): sh.text(x + 2, y + h - 9 - 5.2 * i, t, 2.5, k="colour legend")
    if engraving: D.engraving_table(sh, engraving, *(free.find(122, 6 * (4 + max(1, -(-len(engraving["cavities"]) // 8))) + 2, (380, 330)) or (14, 40)))
    return sh, legend
