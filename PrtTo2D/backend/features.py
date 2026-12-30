"""Face adjacency graph (AAG) and hole recognition.

The AAG has one node per face (its index in comp["faces"]) and one edge per pair of faces that
share a B-rep edge, labelled convex / concave / tangent by OCCT's BRepOffset_Analyse.
Features are patterns in that graph: a blind hole is an internal cylinder with a concave edge to
a floor square to its axis; a counterbore is a blind bore whose floor also touches a smaller
coaxial hole. (Joshi & Chang 1988, graph-based recognition of machined features.)"""
import ocpcompat  # noqa
import math
try:
    from OCP.TopTools import TopTools_IndexedMapOfShape, TopTools_IndexedDataMapOfShapeListOfShape
except ImportError:  # OCP 8 / OCCT 8
    from OCP.collections import (IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as TopTools_IndexedMapOfShape,
                                 IndexedDataMap_TopoDS_Shape_List_TopoDS_Shape_TopTools_ShapeMapHasher
                                 as TopTools_IndexedDataMapOfShapeListOfShape)
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX, TopAbs_REVERSED, TopAbs_IN
from OCP.TopoDS import TopoDS
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepTools import BRepTools
from OCP.BRepOffset import BRepOffset_Analyse
from OCP.ChFiDS import ChFiDS_Concave, ChFiDS_Convex, ChFiDS_Tangential
from OCP.GeomAbs import GeomAbs_Plane, GeomAbs_Cylinder, GeomAbs_Cone
from OCP.GProp import GProp_GProps
from OCP.BRepGProp import BRepGProp, BRepGProp_Face
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.gp import gp_Lin, gp_Pnt, gp_Dir, gp_Pnt2d, gp_Vec

MIN_FACE_AREA = 0.5  # mm²; smaller faces (engraving walls, slivers) get no dimension or callout
KIND = {ChFiDS_Concave: "concave", ChFiDS_Convex: "convex", ChFiDS_Tangential: "tangent"}
TANGENT_DEG = 1   # faces meeting within this angle count as tangent

def _v(p): return (p.X(), p.Y(), p.Z())
def _dot(a, b): return sum(i * j for i, j in zip(a, b))

def aag(solid, faces):
    """{face index: {neighbour index: 'convex' | 'concave' | 'tangent' | 'other'}}."""
    fmap = TopTools_IndexedMapOfShape()
    for f in faces: fmap.Add(f)
    emap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(solid, TopAbs_EDGE, TopAbs_FACE, emap)
    an = BRepOffset_Analyse(solid, math.radians(TANGENT_DEG))
    g = {i: {} for i in range(len(faces))}
    for k in range(1, emap.Extent() + 1):
        fs = {fmap.FindIndex(f) - 1 for f in emap.FindFromIndex(k)} - {-1}
        if len(fs) != 2: continue   # seam edge (a face meets itself) or a free edge
        a, b = fs
        iv = next(iter(an.Type(TopoDS.Edge_s(emap.FindKey(k)))), None)
        g[a][b] = g[b][a] = KIND.get(iv.Type(), "other") if iv else "other"
    return g

def _cylinder(f):
    """(radius, axis direction with one sign per line, axis point nearest the origin, swept angle, internal)."""
    c = BRepAdaptor_Surface(f).Cylinder(); ax = c.Axis()
    d = _v(ax.Direction()); d = d if max(d, key=abs) > 0 else tuple(-x for x in d)
    p = _v(ax.Location()); t = _dot(p, d)
    u0, u1, _, _ = BRepTools.UVBounds_s(f)
    away = c.Direct() != (f.Orientation() == TopAbs_REVERSED)   # material normal points away from the axis: a boss
    return c.Radius(), d, tuple(round(pi - t * di, 3) + 0.0 for pi, di in zip(p, d)), u1 - u0, not away

def _span(faces, d):
    ts = []
    for f in faces:
        ex = TopExp_Explorer(f, TopAbs_VERTEX)
        while ex.More(): ts.append(_dot(_v(BRep_Tool.Pnt_s(TopoDS.Vertex_s(ex.Current()))), d)); ex.Next()
    return min(ts), max(ts)

def _is_floor(f, d):
    """A plane square to the axis (flat-bottom hole) or a cone (drill point)."""
    sf = BRepAdaptor_Surface(f); t = sf.GetType()
    return t == GeomAbs_Cone or (t == GeomAbs_Plane and abs(abs(_dot(_v(sf.Plane().Axis().Direction()), d)) - 1) < 1e-6)

def ruling(comp, ids):
    """The faces that decide the tolerance of a size ending on the faces ids: the ones painted by hand when there are any, else all."""
    on = comp.get("paint", {}); by_hand = [i for i in ids if i in on and on[i] == comp["faces"][i][1]]   # not one whose colour was deleted since
    return by_hand or ids

def codes_of(comp, ids): return [comp["faces"][i][1] for i in ruling(comp, ids)]

def _cyl_groups(comp):
    """(faces, aag, cylinder groups). A full cylinder is often split into two half faces, and a fillet
    can be split along its length: faces on one axis line with one radius and side form one group."""
    if "_cyl" not in comp:
        faces = [f for f, _ in comp["faces"]]; g = aag(comp["solid"], faces); groups = {}
        for i, f in enumerate(faces):
            if BRepAdaptor_Surface(f).GetType() != GeomAbs_Cylinder: continue
            r, d, p, sweep, internal = _cylinder(f)
            axis = (tuple(round(x, 6) + 0.0 for x in d), p)
            h = groups.setdefault((round(r, 3), axis, internal), dict(r=r, dir=d, pos=p, axis=axis, internal=internal, faces=[], sweep=0.0))
            h["faces"].append(i); h["sweep"] += sweep
        for h in groups.values(): h["codes"] = sorted(set(codes_of(comp, h["faces"])) - {None})
        comp["_cyl"] = (faces, g, list(groups.values()))
    return comp["_cyl"]

def arcs(comp):
    """Cylinder groups covering less than a full circle (fillets, rounds, slot ends), for R callouts:
    r, dir, pos, codes and pt, a point on the arc for the leader."""
    faces, _, groups = _cyl_groups(comp); out = []
    for h in groups:
        if h["sweep"] >= 2 * math.pi - .01: continue
        f = faces[h["faces"][0]]; u0, u1, v0, v1 = BRepTools.UVBounds_s(f)
        out.append(dict(r=h["r"], dir=h["dir"], pos=h["pos"], codes=h["codes"], pt=_v(BRepAdaptor_Surface(f).Value((u0 + u1) / 2, (v0 + v1) / 2))))
    return out

def bevels(comp):
    """Plane faces square to one model axis and tilted to the other two: chamfers, angled walls, drafts.
    axis = the model axis they are square to (the view along it shows them edge-on), angle = degrees to
    the nearer of the other two axes, legs = extents along those two axes, chamfer = 45° and convex on
    every edge, pt = centroid, codes. Faces under MIN_FACE_AREA (engraving, slivers) are skipped."""
    if "_bev" in comp: return comp["_bev"]
    _, g, _ = _cyl_groups(comp); out = []
    for i, (f, code) in enumerate(comp["faces"]):
        sf = BRepAdaptor_Surface(f)
        if sf.GetType() != GeomAbs_Plane: continue
        n = _v(sf.Plane().Axis().Direction()); flat = [k for k in range(3) if abs(n[k]) < 1e-6]
        if len(flat) != 1: continue   # axis-aligned (two zeros) or tilted in 3D (none)
        m = flat[0]; o = [k for k in range(3) if k != m]
        ang = math.degrees(math.atan2(abs(n[o[0]]), abs(n[o[1]]))); ang = min(ang, 90 - ang)
        gp = GProp_GProps(); BRepGProp.SurfaceProperties_s(f, gp)
        if gp.Mass() < MIN_FACE_AREA or ang < .1: continue
        legs = tuple(hi - lo for lo, hi in (_span([f], tuple(float(k == j) for k in range(3))) for j in o))
        out.append(dict(axis=m, angle=ang, legs=legs, chamfer=abs(ang - 45) < .5 and set(g[i].values()) <= {"convex"},
                        pt=_v(gp.CentreOfMass()), area=gp.Mass(), codes=[code] if code else []))
    comp["_bev"] = out; return out

def _bores(h, faces):
    """(diameter, depth from the surface, span) of counterbore h: two when both ends are bored to one size (_cyl_groups joins those)."""
    out = []
    for lo, hi in sorted(_span([faces[i]], h["dir"]) for i in h["faces"]):
        if out and lo <= out[-1][1] + .01: out[-1][1] = max(hi, out[-1][1])
        else: out.append([lo, hi])
    outer = lambda lo, hi: max((d for _, d, s in h["cbore"] if abs(s[0] - hi) < .01 or abs(s[1] - lo) < .01), default=0)   # the wider step before it
    return [(2 * h["r"], hi - lo + outer(lo, hi), (lo, hi)) for lo, hi in out]

def holes(comp):
    """Cylinders spanning half a circle or more, as features with kind thru | blind | boss | partial,
    depth and span = (lo, hi) along `dir`, codes (face colours) and, for a counterbored hole,
    cbore = [(diameter, depth from the surface, span of the bore)]: one per bore, from either end or stepped, widest first.
    Works for any axis direction; the drawing decides which ones it can show."""
    if "_holes" in comp: return comp["_holes"]
    faces, g, groups = _cyl_groups(comp)
    feats = []
    for h in groups:
        if h["sweep"] < math.pi - .01: continue   # fillets and rounds are not holes
        lo, hi = _span([faces[i] for i in h["faces"]], h["dir"])
        h["nb"] = {j: k for i in h["faces"] for j, k in g[i].items() if j not in h["faces"]}
        h["floor"] = [j for j, k in h["nb"].items() if k == "concave" and _is_floor(faces[j], h["dir"])]
        h.update(depth=hi - lo, span=(lo, hi), cbore=[],
                 kind="partial" if h["sweep"] < 2 * math.pi - .01 else "boss" if not h["internal"] else "blind" if h["floor"] else "thru")
        feats.append(h)
    for big in sorted((h for h in feats if h["kind"] == "blind"), key=lambda h: -h["r"]):   # counterbore: the bore's floor touches a smaller coaxial hole
        for small in feats:
            if small["internal"] and small["kind"] in ("thru", "blind") and small["r"] < big["r"] \
               and small["axis"] == big["axis"] and any(j in small["nb"] for j in big["floor"]):
                small["cbore"] += [*big["cbore"], *_bores(big, faces)]; big["kind"] = "cbore"
    for h in feats: h["cbore"].sort(reverse=True)   # not the face order of the file
    comp["_holes"] = [h for h in feats if h["kind"] != "cbore"]   # the bore is printed on its hole's callout
    return comp["_holes"]

def _hits(comp, p, d):
    """True when the ray from p along d meets the part (beyond 1 µm)."""
    if "_ray" not in comp: comp["_ray"] = IntCurvesFace_ShapeIntersector(); comp["_ray"].Load(comp["solid"], 1e-6)
    r = comp["_ray"]; r.Perform(gp_Lin(gp_Pnt(*p), gp_Dir(*d)), 1e-3, 1e9); return r.NbPnt() > 0

def plane_faces(comp):
    """Per face of comp["faces"]: None, or for a plane (outward normal, a point inside the face, area,
    internal). Internal: a ray from the face along its outward normal meets the part again, so the
    face looks into a pocket or slot instead of out of the part."""
    if "_pf" in comp: return comp["_pf"]
    out = []
    for f, _ in comp["faces"]:
        if BRepAdaptor_Surface(f).GetType() != GeomAbs_Plane: out.append(None); continue
        u0, u1, v0, v1 = BRepTools.UVBounds_s(f)
        uv = next(((u0 + (u1 - u0) * i, v0 + (v1 - v0) * j) for i, j in ((.5, .5), (.25, .25), (.75, .75), (.25, .75), (.75, .25), (.5, .2), (.5, .8), (.2, .5), (.8, .5))
                   if BRepClass_FaceClassifier(f, gp_Pnt2d(u0 + (u1 - u0) * i, v0 + (v1 - v0) * j), 1e-7).State() == TopAbs_IN), None)
        if uv is None: out.append(None); continue   # shortcut: a thin face none of the 9 samples hits; sample finer if real parts miss walls
        pt, n = gp_Pnt(), gp_Vec(); BRepGProp_Face(f).Normal(*uv, pt, n)   # outward: the face orientation is applied
        n = _v(n.Normalized()); g = GProp_GProps(); BRepGProp.SurfaceProperties_s(f, g)
        out.append((n, _v(pt), g.Mass(), _hits(comp, _v(pt), n)))
    comp["_pf"] = out; return out

def pockets(comp, U):
    """Through pockets along U (wire-cut work): internal plane walls square to U, joined by their corner
    radii into one group per pocket, whose void is open at both ends along U. [point inside one wall]."""
    faces, g, groups = _cyl_groups(comp); pf = plane_faces(comp)
    walls = {i for i, x in enumerate(pf) if x and x[3] and x[2] >= MIN_FACE_AREA and abs(_dot(x[0], U)) < 1e-6}
    corners = {i for h in groups if h["internal"] and h["sweep"] < math.pi and abs(abs(_dot(h["dir"], U)) - 1) < 1e-6 for i in h["faces"]}
    seen, out = set(), []
    for w in sorted(walls):
        if w in seen: continue
        grp, stack = set(), [w]
        while stack:
            i = stack.pop()
            if i not in grp and i in walls | corners: grp.add(i); stack += list(g[i])
        seen |= grp
        n, p = pf[w][:2]; q = tuple(a + .05 * b for a, b in zip(p, n))   # just inside the void
        if not _hits(comp, q, U) and not _hits(comp, q, tuple(-u for u in U)): out.append(p)
    return out
