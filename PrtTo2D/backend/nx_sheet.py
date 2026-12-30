"""NX journal: runs inside Siemens NX, started by nxpackage.py or MAKE_DRAWING.cmd:
    run_journal.exe nx_sheet.py -args <sheet.json> <new drawing.prt> [<3D part.prt>]
Draws the app's sheet, with every edit on it, as an NX drawing at 1:1. With the 3D part, and a sheet that carries its views
and dimensions (reference.build), those are real: views of the part, and dimensions on its edges that follow it, with their
tolerances. Each one is checked against the app's value; what NX cannot make, or measures otherwise, is drawn as a note and
reported. Without the 3D part everything is curves in one view and notes. An existing file is never overwritten."""
import json
import math
import os
import re
import sys
import time
import traceback

import NXOpen
import NXOpen.Annotations
import NXOpen.Drawings
import NXOpen.Preferences
import NXOpen.UF

S = NXOpen.Session.GetSession()
UF = NXOpen.UF.UFSession.GetUFSession()
CAP = 0.72            # height of a capital, as a part of the sheet's text size
PROBE = "0123456789"
problems = {}         # what went wrong but did not stop the drawing -> how often


def say(msg):
    print(msg, flush=True)


def attempt(what, fn, *args):
    """Looks only: when NX refuses, the drawing goes on and the report says so."""
    try:
        return fn(*args)
    except Exception as e:
        key = "%s: %s" % (what, e)
        problems[key] = problems.get(key, 0) + 1


def p3(x, y):
    return NXOpen.Point3d(float(x), float(y), 0.0)


def draw_lines(part, lines):
    width = NXOpen.DisplayableObject.ObjectWidth
    widths = {"CHAIN": width.Normal, "VISIBLE": width.Normal, "BORDER": width.Thick}
    for layer, paths in lines.items():
        made = [part.Curves.CreateLine(p3(*a), p3(*b)) for path in paths for a, b in zip(path, path[1:]) if a != b]
        if made:
            attempt("line width of " + layer, line_width, made, widths.get(layer, width.Thin))


def line_width(objects, width):
    m = S.DisplayManager.NewDisplayModification()
    try:
        m.ApplyToAllFaces = False
        m.ApplyToOwningParts = False
        m.NewWidth = width
        m.Apply(objects)
    finally:
        m.Dispose()


def new_sheet(part, w, h):
    b = part.DrawingSheets.DrawingSheetBuilder(NXOpen.Drawings.DrawingSheet.Null)
    try:
        attempt("sheet setting", setattr, b, "AutoStartViewCreation", False)
        b.Option = NXOpen.Drawings.DrawingSheetBuilder.SheetOption.CustomSize
        b.Units = NXOpen.Drawings.DrawingSheetBuilder.SheetUnits.Metric
        b.Height, b.Length = float(h), float(w)
        b.ScaleNumerator, b.ScaleDenominator = 1.0, 1.0
        attempt("projection angle", setattr, b, "ProjectionAngle", NXOpen.Drawings.DrawingSheetBuilder.SheetProjectionAngle.Third)
        b.Commit()
    finally:
        b.Destroy()
    sheet = list(part.DrawingSheets)[0]
    sheet.Open()
    if abs(sheet.Length - w) > 0.1 or abs(sheet.Height - h) > 0.1:
        raise RuntimeError("the sheet came out %.1f x %.1f mm" % (sheet.Length, sheet.Height))


def show_lines(part, w, h):
    """The curves in a 1:1 top view, their (0, 0) on the sheet's corner."""
    b = part.DraftingViews.CreateBaseViewBuilder(NXOpen.Drawings.BaseView.Null)
    try:
        b.SelectModelView.SelectedView = next(v for v in part.ModelingViews if v.Name == "Top")
        b.Scale.Numerator, b.Scale.Denominator = 1.0, 1.0
        b.Placement.Placement.SetValue(NXOpen.TaggedObject.Null, part.Views.WorkView, p3(w / 2, h / 2))
        view = b.Commit()
    finally:
        b.Destroy()
    at = UF.View.MapModelToDrawing(view.Tag, [0.0, 0.0, 0.0])
    ref = view.GetDrawingReferencePoint()
    view.SetDrawingReferencePoint(p3(ref.X - at[0], ref.Y - at[1]))
    far = UF.View.MapModelToDrawing(view.Tag, [float(w), float(h), 0.0])
    if abs(far[0] - w) > 0.01 or abs(far[1] - h) > 0.01:
        raise RuntimeError("the drawing's view has the wrong scale or place")


def note(part, t, size, font):
    b = part.Annotations.CreateDraftingNoteBuilder(NXOpen.Annotations.SimpleDraftingAid.Null)
    try:
        b.Text.TextBlock.SetText([t["t"].replace("<", "<<")])     # a single < starts an NX control code
        look = b.Style.LetteringStyle
        look.GeneralTextSize = float(size)
        look.Angle = float(t["r"])
        if font is not None:
            look.GeneralTextFont = font
        b.Origin.Origin.SetValue(NXOpen.TaggedObject.Null, NXOpen.View.Null, p3(t["x"], t["y"]))
        return b.Commit()
    finally:
        b.Destroy()


def box(n, angle):
    """(centre x, centre y, length) of a note as NX drew it."""
    (x, y, _), length, height = UF.Drf.AskAnnotationTextBox(n.Tag)     # x, y: the upper left corner, seen along the text
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return x + length / 2 * c + height / 2 * s, y + length / 2 * s - height / 2 * c, length


def texts_size(part, probe_width):
    font = attempt("Arial font", lambda: part.Fonts.AddFont("Arial", NXOpen.FontCollection.Type.Standard))
    # NX sizes a font its own way: measure one note and scale, so that every text is as wide as on the app's sheet
    n = note(part, {"t": PROBE, "x": 50, "y": 50, "r": 0}, 10.0, font)
    k = probe_width * 10.0 / max(box(n, 0)[2], 0.1)
    if not 0.3 < k < 3:
        problems["text size not measured"] = 1
        k = CAP
    S.UpdateManager.AddObjectsToDeleteList([n])
    S.UpdateManager.DoUpdate(S.SetUndoMark(NXOpen.Session.MarkVisibility.Invisible, "del"))
    Look.font, Look.k = font, k


def write_texts(part, texts):
    font, k = Look.font, Look.k
    for t in texts:
        n = note(part, t, t["h"] * k, font)
        c, s = math.cos(math.radians(t["r"])), math.sin(math.radians(t["r"]))
        want = t["x"] + t["w"] / 2 * c - t["h"] * CAP / 2 * s, t["y"] + t["w"] / 2 * s + t["h"] * CAP / 2 * c

        def place():
            x, y, _ = box(n, t["r"])
            o = n.AnnotationOrigin
            n.AnnotationOrigin = p3(o.X + want[0] - x, o.Y + want[1] - y)
        attempt("text position", place)


# --- real views and dimensions of the 3D part ---------------------------------------------------------------

A = NXOpen.Annotations
Snap = NXOpen.InferSnapType.SnapType
NEAR = 0.003          # mm: as close as a place on the part must be to where the app measured
O3 = NXOpen.Point3d(0.0, 0.0, 0.0)


def dot(a, b):
    return sum(i * j for i, j in zip(a, b))


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def matrix(x, y):
    m = NXOpen.Matrix3x3()
    z = cross(x, y)
    y = cross(z, x)                       # square to the last digit
    m.Xx, m.Xy, m.Xz = x
    m.Yx, m.Yy, m.Yz = y
    m.Zx, m.Zy, m.Zz = z
    return m


def add_model(part, path, place):
    """The 3D part as the drawing's component: the drawing follows it. -> its bodies as they stand in the drawing."""
    model, status = S.Parts.OpenBase(path)
    status.Dispose()
    solids = [b for b in model.Bodies if b.IsSolidBody]
    shown = next((r for r in model.GetAllReferenceSets() if r.Name == "MODEL"), None)
    if shown is not None:
        tags = {o.Tag for o in shown.AskMembersInReferenceSet()}
        solids = [b for b in solids if b.Tag in tags]
    if shown is None or not solids:
        shown, solids = None, [b for b in model.Bodies if b.IsSolidBody]
    m = NXOpen.Matrix3x3()                # rows of a matrix in NX are the component's axes
    (m.Xx, m.Yx, m.Zx, x), (m.Xy, m.Yy, m.Zy, y), (m.Xz, m.Yz, m.Zz, z) = place
    c, status = part.ComponentAssembly.AddComponent(model, "MODEL" if shown is not None else "Entire Part", "PART", NXOpen.Point3d(x, y, z), m, -1)
    status.Dispose()
    return [c.FindOccurrence(b) for b in solids]


def read_edges(bodies):
    """[(edge, end points, circle or None)]; circle = (centre, axis, radius)."""
    out = []
    for body in bodies:
        for e in body.GetEdges():
            ends = [(p.X, p.Y, p.Z) for p in e.GetVertices()]
            circle = None
            if e.SolidEdgeType == NXOpen.Edge.EdgeType.Circular:
                a = UF.Eval.AskArc(UF.Eval.Initialize2(e.Tag))
                circle = tuple(a.Center), cross(a.XAxis, a.YAxis), a.Radius
            out.append((e, ends, circle))
    return out


class View:
    """One view of the sheet as a real drafting view, and the part's edges as it shows them."""

    def __init__(s, d, edges):
        s.d, s.view, s.origins = d, None, {}
        s.n = cross(d["x"], d["y"])
        s.edges = edges

    def flat(s, p):
        return dot(p, s.d["x"]), dot(p, s.d["y"])

    def ends(s, q, ax, centre):
        """The part's places level with q along the sheet's axis ax, best first: [(edge, snap, point)]."""
        found = []
        for e, ends, circle in s.edges:
            spots = [(Snap.Start if i == 0 else Snap.End, p, 0.0) for i, p in enumerate(ends)]
            if circle and abs(abs(dot(circle[1], s.n)) - 1) < 1e-6:
                c, _, r = circle
                spots.append((Snap.Center, c, 0.0 if centre else 0.4))
                spots += [(Snap.Quadrant, tuple(c[k] + g * r * s.d["xy"[ax]][k] for k in range(3)), 0.3) for g in (-1, 1)]
            elif circle and abs(dot(circle[1], s.n)) < 1e-6:      # a hole seen from its side: its outline
                c, a, r = circle
                w = cross(s.n, a)
                spots += [(Snap.Quadrant, tuple(c[k] + g * r * w[k] for k in range(3)), 0.1) for g in (-1, 1)]
            for snap, p, extra in spots:
                f = s.flat(p)
                if abs(f[ax] - q[ax]) < NEAR:
                    away = abs(f[1 - ax] - q[1 - ax])
                    found.append(((0.0 if away < NEAR else 1.0 + away) + extra - 1e-4 * dot(p, s.n), len(found), e, snap, NXOpen.Point3d(*p)))
        found = [f[2:] for f in sorted(found, key=lambda f: f[:2])]
        return (s.middle(q, ax) if centre else []) + found[:4] + s.crossing(q, ax)

    def middle(s, q, ax):
        """Straight edges with their middle level with q: the centre of a pocket or a rib."""
        out = []
        for e, ends, circle in s.edges:
            if not circle and len(ends) == 2 and e.SolidEdgeType == NXOpen.Edge.EdgeType.Linear:
                m = tuple((a + b) / 2 for a, b in zip(*ends))
                f = s.flat(m)
                if abs(f[ax] - q[ax]) < NEAR and abs(s.flat(ends[0])[ax] - s.flat(ends[1])[ax]) > 0.05 and abs(f[1 - ax] - q[1 - ax]) < 16:
                    out.append((abs(f[1 - ax] - q[1 - ax]) - 1e-4 * dot(m, s.n), len(out), e, Snap.Mid, NXOpen.Point3d(*m)))
        return [f[2:] for f in sorted(out, key=lambda f: f[:2])[:3]]

    def crossing(s, q, ax):
        """Two straight edges that would meet at q if they went on: a corner that a round took away."""
        near = []
        for e, ends, circle in s.edges:
            if circle or len(ends) != 2 or e.SolidEdgeType != NXOpen.Edge.EdgeType.Linear:
                continue
            a, b = (s.flat(p) for p in ends)
            n = math.dist(a, b)
            if n < 0.01 or abs((q[0] - a[0]) * (b[1] - a[1]) - (q[1] - a[1]) * (b[0] - a[0])) / n > NEAR:
                continue
            i = min((0, 1), key=lambda i: math.dist((a, b)[i], q))
            near.append((math.dist((a, b)[i], q) - 1e-4 * dot(ends[0], s.n), len(near), e, ends[i], (b[0] - a[0]) / n, (b[1] - a[1]) / n))
        near.sort(key=lambda f: f[:2])
        return [(f[2], Snap.Intersection, NXOpen.Point3d(*f[3]), g[2], NXOpen.Point3d(*g[3])) for i, f in enumerate(near[:8]) for g in near[i + 1:8]
                if abs(f[4] * g[5] - f[5] * g[4]) > 0.05][:4]


def pick(b, v, end):
    """Give a dimension one of its ends: a place on an edge, or where two edges cross."""
    if len(end) == 5:
        b.SetValue(end[1], end[0], v.view, end[2], end[3], v.view, end[4])
    else:
        b.SetValue(end[1], end[0], v.view, end[2], None, None, O3)


def model_views(part, views):
    """A model view in each direction the sheet looks; before there is a sheet, NX has no other place for them."""
    top = next(m for m in part.ModelingViews if m.Name == "Top")
    for v in views:
        if v.d["kind"] != "section":
            if part.ModelingViews.WorkView.Tag != top.Tag:        # the last one saved is on display: turning it would change it
                part.Layouts.Current.ReplaceView(part.ModelingViews.WorkView, top, True)
            work = part.ModelingViews.WorkView
            work.Orient(matrix(v.d["x"], v.d["y"]))
            part.Views.SaveAs(work, "SHEET%d" % v.d["id"], False, False)


def style_view(b, hidden):
    g = b.Style
    h = g.ViewStyleHiddenLines
    h.HiddenLine = True
    h.Font = NXOpen.Preferences.Font.Dashed if hidden else NXOpen.Preferences.Font.Invisible
    attempt("smooth edges", setattr, g.ViewStyleSmoothEdges, "SmoothEdge", False)
    attempt("view label", setattr, g.ViewStyleGeneral, "ViewLabel", False)
    attempt("centre lines", setattr, g.ViewStyleGeneral, "Centerlines", False)


def make_view(part, sheet, v, views):
    d, scale = v.d, v.d["s"]
    mid = p3((d["box"][0] + d["box"][2]) / 2, (d["box"][1] + d["box"][3]) / 2)
    if d["kind"] == "section":
        v.view = section_view(part, sheet, v, views[d["parent"]], mid)
    else:
        b = part.DraftingViews.CreateBaseViewBuilder(NXOpen.Drawings.BaseView.Null)
        try:
            b.SelectModelView.SelectedView = next(m for m in part.ModelingViews if m.Name == "SHEET%d" % d["id"])
            b.Scale.Numerator, b.Scale.Denominator = (float(scale), 1.0) if scale >= 1 else (1.0, 1.0 / scale)
            style_view(b, d["hidden"])
            b.Placement.Placement.SetValue(NXOpen.TaggedObject.Null, part.Views.WorkView, mid)
            v.view = b.Commit()
        finally:
            b.Destroy()
    if d["kind"] == "detail":
        zero = UF.View.MapModelToDrawing(v.view.Tag, [0.0, 0.0, 0.0])
        x, y = zero[0] - d["o"][0], zero[1] - d["o"][1]
        UF.Draw.DefineViewManualRect(v.view.Tag, [d["box"][0] + x, d["box"][1] + y, d["box"][2] + x, d["box"][3] + y])
    zero = UF.View.MapModelToDrawing(v.view.Tag, [0.0, 0.0, 0.0])
    ref = v.view.GetDrawingReferencePoint()
    v.view.SetDrawingReferencePoint(p3(ref.X + d["o"][0] - zero[0], ref.Y + d["o"][1] - zero[1]))
    for p in ((0.0, 0.0, 0.0), (7.0, 11.0, 13.0)):         # turned and scaled as on the app's sheet?
        at, f = UF.View.MapModelToDrawing(v.view.Tag, list(p)), v.flat(p)
        if math.hypot(at[0] - d["o"][0] - scale * f[0], at[1] - d["o"][1] - scale * f[1]) > 0.02:
            raise RuntimeError("NX shows it in another place or direction")


def section_view(part, sheet, v, parent, mid):
    d, P = v.d, parent.d
    if parent.view is None:
        raise RuntimeError("the view it cuts is missing")
    step, look = ([round(dot(a, P[k]), 9) for k in "xy"] + [0.0] for a in (d["x"], [-t for t in v.n]))
    if not any(step):
        step = [round(dot(d["y"], P[k]), 9) for k in "xy"] + [0.0]
    cut = [[P["o"][k] + P["s"] * p[k] for k in (0, 1)] for p in d["cut"]]
    along = 0 if abs(step[0]) > 0.5 else 1
    before = {n.Tag for n in part.Notes}
    T = NXOpen.UF.Draw.SxsegType
    def at(p):
        o = NXOpen.UF.Drf.Object()
        o.ObjectTag, o.ObjectViewTag, o.ObjectAssocType = 0, parent.view.Tag, NXOpen.UF.Drf.AssocType.DWG_POS
        o.AssocDwgPos = [float(p[0]), float(p[1])]
        return o
    pieces = [(p, q) for p, q in zip(cut, cut[1:]) if abs(p[along] - q[along]) > 1e-6]
    if len(pieces) == 1:
        tag = UF.Draw.CreateSimpleSxview(sheet.Tag, float(d["s"]), step, look, parent.view.Tag, at([(a + b) / 2 for a, b in zip(*pieces[0])]), [mid.X, mid.Y])
    else:
        segs = []
        def seg(kind, p):
            g = NXOpen.UF.Draw.SxlineSxsegs()
            g.SxsegType, g.SxsegObject, g.SxsegAngle = kind, at(p), 0.0
            segs.append(g)
        seg(T.SXSEG_ARROW, cut[0])
        for i, (p, q) in enumerate(pieces):
            seg(T.SXSEG_CUT, [(a + b) / 2 for a, b in zip(p, q)])
            if i < len(pieces) - 1:
                seg(T.SXSEG_BEND, [(a + b) / 2 for a, b in zip(q, pieces[i + 1][0])])
        seg(T.SXSEG_ARROW, cut[-1])
        tag = UF.Draw.CreateSteppedSxview(sheet.Tag, float(d["s"]), step, look, parent.view.Tag, len(segs), segs, [mid.X, mid.Y])
    def hide():                               # the sheet draws its own mark
        line = UF.Draw.AskSxlineOfSxview(tag)
        next(l for l in part.Drafting.SectionLines if l.Tag == line).Blank()
        for n in part.Notes:                  # its letters
            if n.Tag not in before:
                n.Blank()
    attempt("section line", hide)
    return next(w for w in sheet.GetDraftingViews() if w.Tag == tag)


def remove(objects):
    if objects:
        S.UpdateManager.AddObjectsToDeleteList(list(objects))
        S.UpdateManager.DoUpdate(S.SetUndoMark(NXOpen.Session.MarkVisibility.Invisible, "del"))


class Look:
    """Text size and font of every dimension, as the notes have them."""
    font, k = None, CAP


def style(b, t):
    y = b.Style
    l = y.LetteringStyle
    l.DimensionTextSize = l.AppendedTextSize = 3.0 * Look.k
    l.ToleranceTextSize = 2.0 * Look.k
    if Look.font is not None:
        l.DimensionTextFont = l.AppendedTextFont = l.ToleranceTextFont = Look.font
    l.TwoLineToleranceTextSize = 2.0 * Look.k
    a = y.LineArrowStyle
    a.ArrowheadLength = 2.5
    thin = A.LineWidth.Thin
    a.FirstArrowLineWidth = a.SecondArrowLineWidth = a.FirstArrowheadWidth = a.SecondArrowheadWidth = thin
    a.FirstExtensionLineWidth = a.SecondExtensionLineWidth = thin
    y.DimensionStyle.DimensionValuePrecision = y.DimensionStyle.AngularDimensionValuePrecision = t["dec"]
    y.DimensionStyle.DimZeroToleranceDisplayStyle = A.ZeroToleranceDisplayStyle.AsZero
    y.UnitsStyle.DecimalPointCharacter = A.DecimalPointCharacter.Period
    y.UnitsStyle.DisplayTrailingZeros = True
    if t["k"] == "ang":
        y.UnitsStyle.AngularSuppressZeros = getattr(A.AngularSuppressZeros, "NotSet")
    if t["k"] == "cha":
        c = y.DimensionStyle
        c.ChamferForm, c.ChamferSymbolType, c.ChamferSymbolName = A.ChamferForm.Symbol, A.ChamferSymbolPlacement.Prefix, "CH "
        c.ChamferLeaderType, c.ChamferStubType = A.ChamferLeaderPlacement.Perpendicular, A.ChamferStubType.TextAfter
    if t["k"] == "ord":
        o = y.OrdinateStyle
        o.DisplayDimensionLine = getattr(A.OrdinateLineArrowDisplayOption, "NotSet")
        o.DisplayNameStyle = A.OrdinateOriginDisplayOption.NoText
        o.DisplayZeroAtBaseline = False


def created(part, before):
    return [d for d in part.Dimensions if d.Tag not in before]


def commit(part, b, t, at):
    before = {d.Tag for d in part.Dimensions}
    try:
        style(b, t)
        b.Origin.Origin.SetValue(NXOpen.TaggedObject.Null, NXOpen.View.Null, at)
        b.Commit()
    finally:
        b.Destroy()
    new = created(part, before)
    if not new:
        raise RuntimeError("NX made no dimension")
    return new[0]


def ordinate(part, v, t, a, b_, at):
    """Measured from the 0.00 place a; all of a view with the same 0.00 share NX's origin."""
    before = {d.Tag for d in part.Dimensions}
    b = part.Dimensions.CreateOrdinateDimensionBuilder(A.OrdinateDimension.Null)
    key = round(a[2].X, 3), round(a[2].Y, 3), round(a[2].Z, 3)
    try:
        style(b, t)
        b.Type = A.BaseOrdinateDimensionBuilderTypes.SingleDimension
        b.Baseline.ActivateBaseline, b.Baseline.ActivatePerpendicular = t["ax"] == 1, t["ax"] == 0
        old = v.origins.get(key)
        if old is None:
            pick(b.OrdinateOrigin, v, a)
        else:
            b.OrdinateOrigin.SetValue(old, v.view, old.AnnotationOrigin)
        pick(b.SecondAssociativities, v, b_)
        k = 1 - t["ax"]                       # NX starts the text at the margin; the app's place is its middle
        edge = list(t["at"])
        edge[k] -= math.copysign(t["half"] + 1.5, edge[k] - v.d["o"][k] - v.d["s"] * t["q"][1][k])
        b.HorizontalInferredMarginLocation = b.VerticalInferredMarginLocation = p3(*edge)
        b.Commit()
    finally:
        b.Destroy()
    new = created(part, before)
    for d in new:
        if isinstance(d, A.OrdinateOriginDimension):
            v.origins[key] = d
    dim = next((d for d in new if not isinstance(d, A.OrdinateOriginDimension)), None)
    if dim is None:
        raise RuntimeError("NX made no dimension")
    return dim


def linear(part, v, t, a, b_, at):
    b = part.Dimensions.CreateRapidDimensionBuilder(A.Dimension.Null)
    M = A.DimensionMeasurementBuilder.MeasurementMethod
    b.Measurement.Method = M.Horizontal if t["ax"] == 0 else M.Vertical
    pick(b.FirstAssociativity, v, a)
    pick(b.SecondAssociativity, v, b_)
    return commit(part, b, t, at)


def round_size(part, v, t, edge, point, at):
    b = part.Dimensions.CreateRadialDimensionBuilder(A.Dimension.Null)
    M = A.DimensionMeasurementBuilder.MeasurementMethod
    b.Measurement.Method = M.Radial if t["k"] == "rad" else M.Diametral
    b.FirstAssociativity.SetValue(edge, v.view, NXOpen.Point3d(*point))
    return commit(part, b, t, at)


def angle(part, v, t, one, two, i, j, at):
    b = part.Dimensions.CreateMinorAngularDimensionBuilder(A.BaseAngularDimension.Null)
    b.FirstAssociativity.SetValue(one[0], v.view, NXOpen.Point3d(*one[1][i]))
    b.SecondAssociativity.SetValue(two[0], v.view, NXOpen.Point3d(*two[1][j]))
    return commit(part, b, t, at)


def chamfer(part, v, t, edge, beside, at):
    b = part.Dimensions.CreateChamferDimensionBuilder(A.ChamferDimension.Null)
    b.FirstAssociativity.SetValue(edge[0], v.view, NXOpen.Point3d(*[(m + n) / 2 for m, n in zip(*edge[1])]))
    b.SecondAssociativity.SetValue(beside[0], v.view, NXOpen.Point3d(*[(m + n) / 2 for m, n in zip(*beside[1])]))
    return commit(part, b, t, at)


def ways(part, v, t):
    """The dimensions NX could make for this measurement, likeliest first, as functions to call."""
    at, k, q = p3(*t["at"]), t["k"], t["q"]
    if k in ("ord", "lin"):
        zero, far = v.ends(q[0], t["ax"], False if k == "ord" else t["cen"]), v.ends(q[1], t["ax"], t["cen"])
        make = ordinate if k == "ord" else linear
        if zero and far and k == "ord" and t["val"] == 0:
            far = zero
        pairs = sorted(((a, b) for a in enumerate(zero[:6]) for b in enumerate(far[:8])), key=lambda p: p[0][0] + p[1][0])[:14]
        return [lambda a=a, b=b: make(part, v, t, a, b, at) for (_, a), (_, b) in pairs]
    lines = []
    if k in ("rad", "dia"):
        r = t["val"] / (1 if k == "rad" else 2)
        for e, ends, c in v.edges:
            if c and abs(c[2] - r) < NEAR and abs(abs(dot(c[1], v.n)) - 1) < 1e-6 and ends + [c[0]]:
                p = min(ends or [tuple(c[0][i] + r * v.d["x"][i] for i in range(3))], key=lambda p: math.dist(v.flat(p), q[0]))
                lines.append((math.dist(v.flat(p), q[0]) - 1e-4 * dot(p, v.n), len(lines), e, p))
        return [lambda e=e, p=p: round_size(part, v, t, e, p, at) for _, _, e, p in sorted(lines, key=lambda l: l[:2])[:4]]
    for e, ends, c in v.edges:
        if c is None and len(ends) == 2 and e.SolidEdgeType == NXOpen.Edge.EdgeType.Linear:
            (x0, y0), (x1, y1) = (v.flat(p) for p in ends)
            n = math.hypot(x1 - x0, y1 - y0)
            if n < 0.01:
                continue
            u = min(1.0, max(0.0, ((q[0][0] - x0) * (x1 - x0) + (q[0][1] - y0) * (y1 - y0)) / n ** 2))
            away = math.hypot(x0 + u * (x1 - x0) - q[0][0], y0 + u * (y1 - y0) - q[0][1])
            if away < 3 or k == "ang":
                lines.append((away - 1e-4 * dot(ends[0], v.n), len(lines), e, ends, math.degrees(math.atan2(y1 - y0, x1 - x0)) % 180))
    lines.sort(key=lambda l: l[:2])
    if k == "cha":
        meets = lambda a, b: any(math.dist(p, q) < NEAR for p in a[3] for q in b[3])
        return [lambda a=a, b=b: chamfer(part, v, t, a[2:4], b[2:4], at) for a in [l for l in lines if abs(l[4] % 90 - 45) < 0.5][:4]
                for b in lines if min(b[4] % 90, 90 - b[4] % 90) < 0.5 and meets(a, b)][:6]
    out = []
    for a in [l for l in lines if l[0] < 3][:10]:
        for b in lines[:200]:
            w = abs(a[4] - b[4])
            if a is not b and min(abs(min(w, 180 - w) - t["val"]), abs(180 - min(w, 180 - w) - t["val"])) < 0.02:
                out += [lambda a=a, b=b, m=m, n=n: angle(part, v, t, a[2:4], b[2:4], m, n, at) for m in (0, 1) for n in (0, 1)]
    return out[:8]


def dress(dim, t):
    """Its tolerance and the words around it."""
    T = A.ToleranceType
    if t["ref"]:
        dim.ToleranceType = T.Reference
    elif t["tol"]:
        up, low = map(float, t["tol"])
        n = max(len(("%.4f" % abs(x)).rstrip("0").split(".")[1]) for x in t["tol"])
        dim.ToleranceType = T.UnilateralAbove if low == 0 else T.UnilateralBelow if up == 0 else T.BilateralOneLine if up == -low else T.BilateralTwoLines
        dim.ToleranceDecimalPlaces = dim.MetricToleranceDecimalPlaces = n
        dim.UpperMetricToleranceValue, dim.LowerMetricToleranceValue = up, low
        if abs(dim.UpperMetricToleranceValue - up) > 1e-6 or abs(dim.LowerMetricToleranceValue - low) > 1e-6 or dim.ToleranceDecimalPlaces != n:
            raise RuntimeError("NX did not take the tolerance")
    else:
        dim.ToleranceType = getattr(T, "NotSet")
    dim.NominalDecimalPlaces = t["dec"]
    if t["dia"]:
        t = dict(t, pre="\u00d8")
    safe = lambda x: [x.replace("<", "<<")]
    if t["k"] == "cha":
        t = dict(t, pre="", post=("\u00d745\u00b0 " + t["post"]).strip())
    if t["pre"] or t["post"] or t["below"]:
        a = dim.GetAppendedText()
        if t["pre"]:
            a.SetBeforeText(safe(t["pre"] + ("" if t["dia"] else " ")))
        if t["post"]:
            a.SetAfterText(safe(" " + t["post"]))
        if t["below"]:
            a.SetBelowText(safe(t["below"]))
        dim.SetAppendedText(a)
    f = dim.GetLetteringPreferences()     # words and tolerance that were not there yet when it was made have NX's own size
    y = f.GetDimensionText()
    f.SetAppendedText(y)
    y.Size = 2.0 * Look.k
    f.SetToleranceText(y)
    dim.SetLetteringPreferences(f)


def real_dimension(part, v, t):
    """The measurement as an NX dimension on the part's own edges, showing what the app shows; else why not."""
    why = "no edge of the part found at its ends"
    for make in ways(part, v, t):
        dim = None
        try:
            dim = make()
            if abs(dim.ComputedSize - t["val"]) > (0.02 if t["k"] == "ang" else 0.0015):
                raise RuntimeError("NX measures %.4f, the app %.4f" % (dim.ComputedSize, t["val"]))
            dress(dim, t)
            shown = "".join(dim.GetDimensionText()[0])
            if t["number"] not in re.findall(r"[0-9.]+", shown):
                raise RuntimeError("NX prints %s, the app %s" % (shown, t["number"]))
            return dim, None
        except Exception as e:
            why = str(e)
            if dim is not None:
                remove([dim])
    return None, why


def centre_label(dim, t):
    """The label where the app has it; NX draws the lines to it."""
    prefs = dim.GetDimensionPreferences()
    if t["k"] == "ord":
        o = prefs.GetOrdinateDimensionPreferences()
        o.DoglegCreationOption = A.OrdinateDoglegCreationOption.Yes
        prefs.SetOrdinateDimensionPreferences(o)
    elif t["k"] != "ang":
        way = A.TextOrientation
        prefs.TextOrientation = way.Aligned if t["k"] == "lin" and t["ax"] == 1 and t["rot"] > 45 else way.ByAngle if t["k"] == "rad" and t["rot"] else way.Horizontal
        if t["k"] == "rad" and t["rot"]:
            prefs.TextOrienationAngle = t["rot"]
    dim.SetDimensionPreferences(prefs)
    dim.AnnotationOrigin = p3(*t["at"])
    if t["k"] != "ang":
        x, y, _ = box(dim, t["rot"])          # what NX puts there is not the middle of its text
        dim.AnnotationOrigin = p3(2 * t["at"][0] - x, 2 * t["at"][1] - y)


def main(src, dst, model=None):
    if os.path.exists(dst):
        raise RuntimeError("the drawing already exists: " + os.path.basename(dst))
    start = time.time()
    with open(src, encoding="utf-8") as f:
        d = json.load(f)
    made, views, dims, texts = False, d.get("views", []), d.get("dims", []), list(d["texts"])
    linked = bool(model and views)
    count = 0
    try:
        part = S.Parts.NewBaseDisplay(dst, NXOpen.BasePart.Units.Millimeters)
        made = True
        if linked:
            edges = read_edges(add_model(part, model, d["place"]))
            views = {v["id"]: View(v, edges) for v in views}
            model_views(part, views.values())
        else:
            draw_lines(part, d["lines"])          # before there is a sheet, so that they are model curves
            for x in views + dims:
                draw_lines(part, x["lines"])
                texts += x["texts"]
        new_sheet(part, d["w"], d["h"])
        if linked:
            sheet = list(part.DrawingSheets)[0]
            draw_lines(part, d["lines"])          # on the sheet itself
            for v in views.values():
                try:
                    make_view(part, sheet, v, views)
                except Exception as e:
                    key = "%s is drawn, not a real view: %s" % (v.d["name"], e)
                    problems[key] = 1
                    if v.view is not None:
                        remove([v.view])
                        v.view = None
                    draw_lines(part, v.d["lines"])
            texts_size(part, d["probe"])
            for t in dims:
                v, why = views[t["view"]], "changed by hand on the sheet"
                dim = None
                if v.view is None:
                    why = "its view is not real"
                elif t["real"]:
                    dim, why = real_dimension(part, v, t)
                if dim is None:
                    key = "%s in %s is a note, not a real dimension: %s" % (t["label"], v.d["name"], why)
                    problems[key] = problems.get(key, 0) + 1
                    draw_lines(part, t["lines"])
                    texts += t["texts"]
                    continue
                count += 1
                attempt("label position", centre_label, dim, t)
        else:
            show_lines(part, d["w"], d["h"])
            texts_size(part, d["probe"])
        write_texts(part, texts)
        part.Save(NXOpen.BasePart.SaveComponents.FalseValue, NXOpen.BasePart.CloseAfterSave.FalseValue)
    except Exception:
        S.Parts.CloseAll(NXOpen.BasePart.CloseModified.CloseModified, None)
        if made and os.path.exists(dst):
            os.remove(dst)      # only ever the file created above
        raise
    S.Parts.CloseAll(NXOpen.BasePart.CloseModified.CloseModified, None)
    for p, n in problems.items():
        say("    %s (%d x)" % (p, n))
    say("[1/1] %-8s %s  %s, %d texts  %.0fs" % ("CHECK" if problems else "OK", os.path.basename(dst),
        "%d of %d dimensions real, linked to the 3D part" % (count, len(dims)) if linked else "a drawn copy, no link to a 3D part", len(texts), time.time() - start))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:4])
    except Exception as ex:
        traceback.print_exc()
        say("[1/1] FAILED   %s (nx_sheet.py line %d)" % (ex, traceback.extract_tb(ex.__traceback__)[-1].lineno))
