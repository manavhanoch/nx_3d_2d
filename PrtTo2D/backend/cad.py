import ocpcompat  # noqa
import io, math, base64
from pathlib import Path
from array import array
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool, XCAFDoc_ColorSurf, XCAFDoc_ColorGen
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDF import TDF_Label
try:
    from OCP.TDF import TDF_LabelSequence  # OCP 7.x (this machine)
except ImportError:  # OCP 8 / OCCT 8
    from OCP.collections import Sequence_TDF_Label as TDF_LabelSequence
from OCP.TDataStd import TDataStd_Name
from OCP.Quantity import Quantity_Color
from OCP.XCAFPrs import XCAFPrs
try:
    from OCP.XCAFPrs import XCAFPrs_IndexedDataMapOfShapeStyle as StyleMap  # OCP 7.x
    StyleMap.FindIndex  # noqa: B018  the OCP 8 collections map has the same methods
except ImportError:  # OCP 8 / OCCT 8
    from OCP.collections import IndexedDataMap_TopoDS_Shape_XCAFPrs_Style_TopTools_ShapeMapHasher as StyleMap
from OCP.IFSelect import IFSelect_RetDone
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_SOLID, TopAbs_FACE, TopAbs_REVERSED
from OCP.TopoDS import TopoDS, TopoDS_Shape
try:
    from OCP.TopTools import TopTools_IndexedMapOfShape  # OCP 7.x
except ImportError:  # OCP 8 / OCCT 8
    from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as TopTools_IndexedMapOfShape
from OCP.BinTools import BinTools, BinTools_FormatVersion_CURRENT
from OCP.TopLoc import TopLoc_Location
from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.BRepGProp import BRepGProp
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.gp import gp_Trsf, gp_Ax3, gp_Pnt, gp_Dir
from tolerances import classify, PALETTE
import tolerances

def _srgb(c):  # OCCT stores linear RGB -> sRGB 0-255
    f = lambda v: 255 * (12.92 * v if v <= .0031308 else 1.055 * v ** (1 / 2.4) - .055)
    return (f(c.Red()), f(c.Green()), f(c.Blue()))

def _color(ct, face, solid):
    c = Quantity_Color()
    for s in (face, solid):
        for k in (XCAFDoc_ColorSurf, XCAFDoc_ColorGen):
            try:
                if ct.GetColor(s, k, c): return _srgb(c)
            except Exception: pass
    return None

def _style_rgb(styles, shape):
    """Colour from the assembly-resolved style map (handles OVER_RIDING_STYLED_ITEM per instance)."""
    i = styles.FindIndex(shape)
    if i:
        st = styles.FindFromIndex(i)
        if st.IsSetColorSurf():
            return _srgb(st.GetColorSurfRGBA().GetRGB())
    return None

def _label_name(lab):
    a = TDataStd_Name()
    return a.Get().ToExtString() if lab.FindAttribute(TDataStd_Name.GetID_s(), a) else ""

def _bodies(st):
    """Every body of every part (product) in the file: (map of its solids by TShape, [(product name, body no., of n)])."""
    labs, seen, who = TDF_LabelSequence(), TopTools_IndexedMapOfShape(), []
    st.GetShapes(labs)
    for i in range(1, labs.Length() + 1):
        lab = labs.Value(i)
        if not XCAFDoc_ShapeTool.IsSimpleShape_s(lab): continue
        name, ex, sols = _label_name(lab), TopExp_Explorer(XCAFDoc_ShapeTool.GetShape_s(lab), TopAbs_SOLID), []
        while ex.More(): sols.append(ex.Current().Located(TopLoc_Location())); ex.Next()
        for k, s in enumerate(sols, 1):
            if not seen.Contains(s): seen.Add(s); who.append((name, k, len(sols)))
    return seen, who

def _name(st, solid, i, bodies):
    """The solid's own name; else its product's name, '(body k)' when the product has several; else 'Part i'."""
    try:
        lab = TDF_Label()
        if st.FindShape(solid, lab, False) and (n := _label_name(lab)): return n
        j = bodies[0].FindIndex(solid.Located(TopLoc_Location()))   # the same body in any instance: match by TShape
        if j:
            n, k, of = bodies[1][j - 1]
            if n: return n if of == 1 else f"{n} (body {k})"
    except Exception: pass
    return f"Part {i + 1}"

def faces_of(shape):
    ex, out = TopExp_Explorer(shape, TopAbs_FACE), []
    while ex.More(): out.append(TopoDS.Face_s(ex.Current())); ex.Next()
    return out

def bbox(shape, precise=True):
    """precise: tight box, no tolerance padding (slow on curved faces); else OCCT's quick box, a little loose."""
    b = Bnd_Box()
    if not precise: BRepBndLib.Add_s(shape, b)
    else:
        try: BRepBndLib.AddOptimal_s(shape, b, False, False)
        except Exception: BRepBndLib.Add_s(shape, b); b.SetGap(0.0)
    try: return b.Get()  # xmin,ymin,zmin,xmax,ymax,zmax (OCCT 7)
    except TypeError:
        lo, hi = b.CornerMin(), b.CornerMax()  # OCCT 8
        return (lo.X(), lo.Y(), lo.Z(), hi.X(), hi.Y(), hi.Z())

def _snap(v, axes):
    """The axis of axes nearest to direction v, with v's sign."""
    a = max(axes, key=lambda a: abs(sum(i * j for i, j in zip(v, a))))
    return a if sum(i * j for i, j in zip(v, a)) > 0 else tuple(-i for i in a)

def align(solid):
    """A part placed tilted in its assembly (e.g. 1.26° off) gives a loose bounding box and slanted views. Rotate it about
    the model origin so the normal of its biggest flat face lies on the nearest model axis, and the biggest flat face
    square to that one on the next. Returns (solid, gp_Trsf) or (solid, None) when it is already square or has no flat face.
    Faces keep their faces_of order, so the colour list still matches."""
    planes = []
    for f in faces_of(solid):
        s = BRepAdaptor_Surface(f)
        if s.GetType() != GeomAbs_Plane: continue
        d = s.Plane().Axis().Direction(); g = GProp_GProps(); BRepGProp.SurfaceProperties_s(f, g)
        planes.append((g.Mass(), (d.X(), d.Y(), d.Z())))
    if not planes: return solid, None
    planes.sort(reverse=True); n1 = planes[0][1]; dot = lambda a, b: sum(i * j for i, j in zip(a, b))
    axes = [(1, 0, 0), (0, 1, 0), (0, 0, 1)]; a1 = _snap(n1, axes); rest = [a for a in axes if abs(dot(a, a1)) < .5]
    n2 = next((n for _, n in planes if abs(dot(n, n1)) < 1e-4), None)
    if n2 is None:   # one flat face (a cylinder end, say): the remaining axis furthest from n1, made square to n1
        a = min(rest, key=lambda a: abs(dot(a, n1))); n2 = [i - dot(a, n1) * j for i, j in zip(a, n1)]
    else: n2 = [i - dot(n2, n1) * j for i, j in zip(n2, n1)]   # drop the last 1e-4 of skew
    k = math.sqrt(dot(n2, n2)); n2 = tuple(i / k for i in n2); a2 = _snap(n2, rest)
    if all(abs(i - j) < 1e-9 for i, j in zip(n1 + n2, a1 + a2)): return solid, None
    o = gp_Pnt(0, 0, 0); t = gp_Trsf(); t.SetDisplacement(gp_Ax3(o, gp_Dir(*n1), gp_Dir(*n2)), gp_Ax3(o, gp_Dir(*a1), gp_Dir(*a2)))
    return TopoDS.Solid_s(BRepBuilderAPI_Transform(solid, t, True).Shape()), t

def to_part(comp, p):
    """A model point (picked in the 3D viewer, which shows the assembly placement) in the aligned part's frame."""
    t = comp.get("align")
    if t is None: return tuple(p)
    q = gp_Pnt(*p).Transformed(t); return (q.X(), q.Y(), q.Z())

class NoSolids(ValueError): pass

def load_step(path):
    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app.NewDocument(TCollection_ExtendedString("MDTV-XCAF"), doc)
    r = STEPCAFControl_Reader(); r.SetColorMode(True); r.SetNameMode(True)
    if r.ReadFile(path) != IFSelect_RetDone: raise ValueError("unreadable STEP file")
    r.Transfer(doc)
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main()); ct = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    labs = TDF_LabelSequence(); st.GetFreeShapes(labs)
    comps, bodies = [], _bodies(st)
    for i in range(1, labs.Length() + 1):
        styles = StyleMap(); XCAFPrs.CollectStyleSettings_s(labs.Value(i), TopLoc_Location(), styles)
        ex = TopExp_Explorer(st.GetShape_s(labs.Value(i)), TopAbs_SOLID)
        while ex.More():
            s = TopoDS.Solid_s(ex.Current()); solid_rgb = _style_rgb(styles, s)
            fs = faces_of(s); rgb = [_style_rgb(styles, f) or solid_rgb or _color(ct, f, s) for f in fs]   # kept for reclassify
            comps.append(dict(name=_name(st, s, len(comps), bodies), solid=s, rgb=rgb, faces=[(f, classify(c)) for f, c in zip(fs, rgb)]))
            ex.Next()
    if not comps: raise NoSolids("no solids found in file")
    return dict(doc=doc, comps=comps)

GEOMETRY_CACHES = {"_hlr", "_bb", "_ray", "_pf", "_refgeo", "_refbox", "_ref", "_refwalls"}   # per-part caches that hold no colour code

def reclassify(model):
    """Match every face's STEP colour against the palette again, after a colour is added, edited or deleted,
    and drop the caches that hold the old codes. The viewer meshes keep their upload colours."""
    for c in model["comps"]: _match(c)

def _match(c):
    on = c.get("paint", {})
    c["faces"] = [(f, on[i] if on.get(i) in PALETTE else classify(rgb)) for i, ((f, _), rgb) in enumerate(zip(c["faces"], c["rgb"]))]
    for k in [k for k in c if isinstance(k, tuple) or k.startswith("_") and k not in GEOMETRY_CACHES]: del c[k]

def paint(c, on):
    """Colours put on faces by hand in the 3D view: {face index in faces_of order: colour key}. They win over the file's colours; a
    face that is not there, or a colour deleted since, is left as in the file."""
    if c.get("paint", {}) != on: c["paint"] = on; _match(c)

def load_parts(path, palette):
    """Read and mesh a STEP file or an NX one (.prt / .zip) in the upload worker process (app.loader): OCP keeps the GIL, so a read in the
    server process would freeze every request. palette = the server's tolerances.PALETTE, for the mesh colours.
    Returns (meshes, parts, warnings), picklable: parts = [(name, solid as BinTools bytes, face RGBs in faces_of order)]."""
    tolerances.PALETTE.clear(); tolerances.PALETTE.update(palette)
    import prt   # here: prt uses this module
    warnings, parts, p = [], [], Path(path)
    if prt.is_prt(p.name): comps, warnings = prt.load(p.name, p.read_bytes()); m = dict(comps=comps)
    else: m = load_step(path)
    for c in m["comps"]:
        b = io.BytesIO(); BinTools.Write_s(c["solid"], b, False, False, BinTools_FormatVersion_CURRENT)
        parts.append((c["name"], b.getvalue(), c["rgb"]))
    return describe(m), parts, warnings

def from_parts(parts):
    """The model from load_parts' parts, in the server process; faces are classified with its own palette."""
    comps = []
    for name, blob, rgb in parts:
        s = TopoDS_Shape(); BinTools.Read_s(s, io.BytesIO(blob)); s, t = align(TopoDS.Solid_s(s))
        comps.append(dict(name=name, solid=s, align=t, rgb=rgb, faces=[(f, classify(c)) for f, c in zip(faces_of(s), rgb)]))
    return dict(comps=comps)

def _b64(a): return base64.b64encode(a.tobytes()).decode()

def describe(model):
    """Compact JSON for the viewer: ONE merged mesh per component, base64 float32/uint32/uint8 buffers
    (vertex colours carry the face colours, so the browser needs one draw call per component)."""
    out = []
    for cid, c in enumerate(model["comps"]):
        bb = bbox(c["solid"], precise=False); diag = math.dist(bb[:3], bb[3:])   # sets the mesh size only: the quick box is enough
        BRepMesh_IncrementalMesh(c["solid"], max(0.03, diag * 0.004), False, 0.8, True)  # relative, parallel
        pos, idx, col, base, nodes = array("f"), array("I"), array("B"), 0, []
        for f, code in c["faces"]:
            loc = TopLoc_Location(); tri = BRep_Tool.Triangulation_s(f, loc)
            nodes.append(tri.NbNodes() if tri else 0)
            if tri is None: continue
            tr, rgb = loc.Transformation(), PALETTE[code]["rgb"] if code in PALETTE else (150, 150, 150)   # a deleted colour shows grey
            M = [tr.Value(r, k) for r in (1, 2, 3) for k in (1, 2, 3, 4)]; ident = loc.IsIdentity(); n = tri.NbNodes()
            for i in range(1, n + 1):
                p = tri.Node(i); x, y, z = p.X(), p.Y(), p.Z()
                if ident: pos.extend((x, y, z))
                else: pos.extend((M[0]*x + M[1]*y + M[2]*z + M[3], M[4]*x + M[5]*y + M[6]*z + M[7], M[8]*x + M[9]*y + M[10]*z + M[11]))
            col.extend(rgb * n)
            rev = f.Orientation() == TopAbs_REVERSED
            for j in range(1, tri.NbTriangles() + 1):
                a, b, d = tri.Triangle(j).Get()
                idx.extend((base + a - 1, base + d - 1, base + b - 1) if rev else (base + a - 1, base + b - 1, base + d - 1))
            base += tri.NbNodes()
        out.append(dict(id=cid, name=c["name"], codes=sorted({x for _, x in c["faces"] if x}),
                        pos=_b64(pos), idx=_b64(idx), col=_b64(col), nodes=nodes))   # nodes: vertices per face, in face order, to find and paint a face
    return out
