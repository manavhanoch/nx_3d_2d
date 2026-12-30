"""Create a 2D drawing part (<name>_dwg.prt) next to each 3D NX part.
Usage: run_journal convert.py -args <file.prt | folder> [more files or folders]

Runs inside NX, offline. Existing drawings are never overwritten."""
import glob
import math
import os
import re
import shutil
import sys
import time
import traceback

import NXOpen
import NXOpen.Annotations
import NXOpen.Drawings
import NXOpen.Preferences
import NXOpen.UF

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "template.prt")
SCALES = [(20, 1), (10, 1), (8, 1), (5, 1), (4, 1), (3, 1), (2, 1), (1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (1, 8), (1, 10), (1, 20), (1, 50)]
SHEET_TOP = 492.0     # upper edge of the first row of views; dimensions go above it
SIDE_GAP = 130.0      # between views side by side, for dimensions of both
ROW_GAP = 110.0
LABEL_GAP = 7.0       # spacing of neighbouring ordinate labels, sheet mm
MAX_SHIFT = 7.5       # how far a label may be staggered sideways from its line
MAX_PER_AXIS = {"top": 16, "side": 10, "section": 7}     # ordinates per direction and kind of view
MIN_EDGE = 3.0        # shorter edges (sheet mm) are left to the 3D model
MAX_DIAMETERS = 8     # per view, one per distinct hole size
MAX_DETAILS = 5

# COLOR CODING.pptx: NX face colour -> tolerance in mm per tool class (CT, NCT, PROTO).
#   "+-"    plus/minus
#   "side"  steel removal allowed on each side
#   "once"  steel removal allowed in total
CLASSES = ("CT", "NCT", "PROTO")
COLOURS = {
    78: ("+-", (0.01, 0.01, 0.02)),        # orange, part area
    129: ("side", (0.0025, 0.005, 0.005)), # medium steel, fitting area
    109: ("+-", (0.1, 0.1, 0.1)),          # medium pink, non functional
    36: ("once", (0.005, 0.01, 0.01)),     # green, matching area
    181: ("once", (0.005, 0.01, 0.01)),    # magenta, modified matching area
    31: ("+-", (0.01, 0.01, 0.02)),        # cyan, sealing area
    6: ("+-", (0.01, 0.01, 0.02)),         # yellow, modified sealing area
}                                          # brown 125 and red 186: "refer 2D drawing", so none here

STEEL = 129
MATCHING = (36, 181)                       # finished in the final adjustment: dimensions marked *
PART_AREA = (78,)
FUNCTIONAL = MATCHING + PART_AREA + (31, 6)

S = NXOpen.Session.GetSession()
UF = NXOpen.UF.UFSession.GetUFSession()


def say(msg):
    print(msg, flush=True)


def collect(args):
    files = []
    for a in args:
        a = os.path.abspath(a.strip('"'))
        files += sorted(glob.glob(os.path.join(glob.escape(a), "*.prt"))) if os.path.isdir(a) else [a]
    return [f for f in files if not f.lower().endswith("_dwg.prt")]


def title_fields(name):
    """36048581-pm-a-3051-a00 -> tool number, type, design level, detail number."""
    m = re.match(r"^(\d+)-([a-z]+)-([a-z])-(\w+)-", name, re.I)
    if not m:
        return {"@TOOL": " ", "@TYPE": " ", "@LEVEL": " ", "@POS": name}
    return {"@TOOL": m[1], "@TYPE": m[2].upper(), "@LEVEL": m[3].upper(), "@POS": m[4]}


def fill_title_block(part, fields):
    for n in list(part.Notes):
        text = "".join(n.GetText())
        if text in fields:
            n.SetText([fields[text]])
    for ts in list(part.Annotations.TableSections):
        t = UF.Tabnot.AskTabularNoteOfSection(ts.Tag)
        for r in range(UF.Tabnot.AskNmRows(t)):
            cell = UF.Tabnot.AskCellAtRowCol(UF.Tabnot.AskNthRow(t, r), UF.Tabnot.AskNthColumn(t, 0))
            if UF.Tabnot.AskCellText(cell) == "@POS":
                UF.Tabnot.SetCellText(cell, fields["@POS"])


def body_box(bodies):
    """Exact box along the absolute axes (the part must be displayed; its WCS may have been moved)."""
    boxes = []
    absolute = UF.Csys.CreateTempCsys([0.0, 0.0, 0.0], UF.Csys.CreateMatrix([1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]))
    for b in bodies:
        low, _, size = UF.ModlGeneral.AskBoundingBoxExact(b.Tag, absolute)
        boxes.append((list(low), [low[i] + size[i] for i in range(3)]))
    return [min(b[0][i] for b in boxes) for i in range(3)], [max(b[1][i] for b in boxes) for i in range(3)]


def turned(rows, v):
    return [sum(r[i] * v[i] for i in range(3)) for r in rows]


def orientation(bodies, lo, hi):
    """Rows (right, up, towards the viewer) that show the functional end with the long side horizontal."""
    z = [(b[2] + b[5]) / 2 for body in bodies for f in body.GetFaces() if f.Color in FUNCTIONAL
         for b in [UF.Modeling.AskFaceData(f.Tag)[3]]]
    front = not z or sum(z) / len(z) >= (lo[2] + hi[2]) / 2
    turn = hi[1] - lo[1] > hi[0] - lo[0] + 0.01
    if front:
        return ((0, 1, 0), (-1, 0, 0), (0, 0, 1)) if turn else ((1, 0, 0), (0, 1, 0), (0, 0, 1))
    return ((0, 1, 0), (1, 0, 0), (0, 0, -1)) if turn else ((-1, 0, 0), (0, 1, 0), (0, 0, -1))


def face_loops(face):
    todo = [(e, {(round(v.X, 3), round(v.Y, 3), round(v.Z, 3)) for v in e.GetVertices()}) for e in face.GetEdges()]
    out = []
    while todo:
        first = todo.pop(0)
        loop, points, grew = [first[0]], set(first[1]), True
        while grew:
            grew = False
            for x in todo[:]:
                if points & x[1]:
                    loop.append(x[0])
                    points |= x[1]
                    todo.remove(x)
                    grew = True
        out.append(loop)
    return out


def loop_box(loop):
    pts = []
    for e in loop:
        if e.SolidEdgeType == NXOpen.Edge.EdgeType.Circular:
            arc = UF.Eval.AskArc(UF.Eval.Initialize2(e.Tag))
            if arc.Limits[1] - arc.Limits[0] > 6.28:
                c, r = arc.Center, arc.Radius
                pts += [(c[0] - r, c[1] - r), (c[0] + r, c[1] + r)]
                continue
        pts += [(v.X, v.Y) for v in e.GetVertices()]
    return [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)] if pts else None


def openings(bodies, rows, mid, unit):
    """Holes and pockets along the viewing direction, in drawing coordinates:
    (round, centre x, centre y, width, height, seen from the front). Engraving is too small to count."""
    out = []
    for body in bodies:
        for face in body.GetFaces():
            kind, _, normal, box, _, _, _ = UF.Modeling.AskFaceData(face.Tag)
            if kind != 22 or abs(normal[2]) < 0.99:
                continue
            loops = [(b, l) for l in face_loops(face) for b in [loop_box(l)] if b]
            loops.sort(key=lambda x: -(x[0][2] - x[0][0]) * (x[0][3] - x[0][1]))
            for b, loop in loops[1:]:
                w, h = (b[2] - b[0]) * unit, (b[3] - b[1]) * unit
                if min(w, h) < 0.7 or max(w, h) < 1.5:
                    continue
                walls = [UF.Modeling.AskFaceData(f.Tag)[3] for e in loop for f in e.GetFaces() if f.Tag != face.Tag]
                sunk = [x for x in walls if (x[2] < box[2] - 0.01 if normal[2] > 0 else x[5] > box[5] + 0.01)]
                if len(sunk) * 2 < len(walls) or not walls:
                    continue                                # a boss, not a hole
                c = turned(rows, [(b[0] + b[2]) / 2 * unit - mid[0], (b[1] + b[3]) / 2 * unit - mid[1], 0.0])
                if rows[0][0] == 0:
                    w, h = h, w
                out.append((len(loop) == 1, c[0], c[1], w, h, normal[2] * rows[2][2] > 0))
    return out


def steel_pockets(bodies, rows, mid, unit):
    """Wire-cut pockets: rectangles between facing steel walls, in the form openings() returns."""
    pairs = ([], [])                        # per part axis: (low, high, from, to along the other axis, bottom, top)
    for body in bodies:
        walls = []
        for f in body.GetFaces():
            if f.Color == STEEL:
                kind, _, n, b, _, _, _ = UF.Modeling.AskFaceData(f.Tag)
                if kind == 22 and max(abs(n[0]), abs(n[1])) > 0.99:
                    a = 0 if abs(n[0]) > 0.99 else 1
                    walls.append((a, n[a] > 0, b))
        for a, up, b in walls:
            if not up:
                continue
            o, facing = 1 - a, []
            for a2, up2, c in walls:
                l, h = max(b[o], c[o]), min(b[o + 3], c[o + 3])
                z0, z1 = max(b[2], c[2]), min(b[5], c[5])
                if a2 == a and not up2 and c[a] - b[a] > 0.7 and h - l > 0.1 and z1 - z0 > 1:
                    facing.append((b[a], c[a], l, h, z0, z1))
            pairs[a].extend(facing)
    found = {}
    for x in pairs[0]:
        for y in pairs[1]:
            cx, cy = (x[0] + x[1]) / 2, (y[0] + y[1]) / 2
            inside = x[0] - 0.01 <= y[2] and y[3] <= x[1] + 0.01 and y[0] - 0.01 <= x[2] and x[3] <= y[1] + 0.01
            # walls must sit around the middle of the pocket, not belong to a neighbouring one
            inside = inside and abs((x[2] + x[3]) / 2 - cy) < 0.1 * (y[1] - y[0]) and abs((y[2] + y[3]) / 2 - cx) < 0.1 * (x[1] - x[0])
            if inside and min(x[5], y[5]) - max(x[4], y[4]) > 1:
                c = turned(rows, [cx * unit - mid[0], cy * unit - mid[1], 0.0])
                w, h = (x[1] - x[0]) * unit, (y[1] - y[0]) * unit
                if rows[0][0] == 0:
                    w, h = h, w
                if max(w, h) >= 1.5:
                    found[(round(c[0], 1), round(c[1], 1), round(w, 2), round(h, 2))] = (False, c[0], c[1], w, h, True)
    # a rectangle around the middle of a smaller pocket spans two pockets, it is not one itself
    kept = []
    for q in sorted(found.values(), key=lambda q: q[3] * q[4]):
        if not any(abs(q[1] - s[1]) < q[3] / 2 and abs(q[2] - s[2]) < q[4] / 2 for s in kept):
            kept.append(q)
    return kept


def cut_lines(holes):
    """Where to section: a horizontal line through the most hole centres, one through the biggest pocket,
    and a vertical one through the biggest pocket (or the most holes)."""
    def best(axis, not_near=None):
        rows = {}
        for h in holes:
            if h[0]:
                rows.setdefault(round(h[1 + axis] / 0.4), {})[(round(h[1], 1), round(h[2], 1))] = h
        rows = [list(r.values()) for r in rows.values()]
        rows = [r for r in rows if not_near is None or abs(r[0][1 + axis] - not_near) > 1.0]
        return max(rows, key=lambda r: (len(r), max(h[3] for h in r)))[0][1 + axis] if rows else None
    pockets = sorted((h for h in holes if not h[0]), key=lambda h: -h[3] * h[4])
    first = best(1)
    if first is None and pockets:
        first = pockets[0][2]
    second = next((p[2] for p in pockets if abs(p[2] - first) > 1.0), None) if first is not None else None
    if second is None and first is not None:
        second = best(1, first)
    return first, second, pockets[0][1] if pockets else best(0)


def choose_layout(w, h, d, holes):
    """Sheet scale and centres of the views, laid out as in the finished reference drawings."""
    if holes and d <= 1.5 * w:
        for num, den in SCALES:
            k = num / den
            if w * k <= 230 and h * k <= 158 and d * k <= 172:
                break
        return {"scale": (num, den), "block": True, "top": (193, 458), "side": (495, 458), "vertical": (737, 440),
                "first": (193, 228), "second": (495, 205), "iso": ((632, 128, 763, 270), (766, 128, 897, 270))}
    cut = bool(holes)
    for num, den in SCALES:
        k = num / den
        end = 100 + w * k + SIDE_GAP + d * k
        bottom = SHEET_TOP - (h + w + (h if cut else 0)) * k - ROW_GAP * (2 if cut else 1)
        if end <= (620 if cut else 830) and bottom >= (160 if end > 520 else 80):
            break
    y1 = SHEET_TOP - h * k / 2
    x2 = 100 + w * k + SIDE_GAP + d * k / 2
    y2 = y1 - (h + w) * k / 2 - ROW_GAP
    plan = {"scale": (num, den), "block": False, "top": (100 + w * k / 2, y1), "side": (x2, y1), "below": (x2, y2)}
    if cut:
        plan["vertical"] = (x2, y2 - (w + h) * k / 2 - ROW_GAP)
        plan["iso"] = ((655, 135, 768, 400), (772, 135, 885, 400))
    else:
        right, ceiling = x2 - d * k / 2 - 85, SHEET_TOP - h * k - 105
        half = (30 + right) / 2
        plan["iso"] = ((30, 45, half - 3, ceiling), (half + 3, 45, right, ceiling))
    return plan


def iso_scale(w, h, d, area, limit):
    for num, den in SCALES:
        k = num / den
        if k <= limit and (w + h) * 0.71 * k <= area[2] - area[0] and (d * 0.82 + (w + h) * 0.41) * k <= area[3] - area[1]:
            break
    return num, den


def centre_view(view, lo, hi, at):
    """NX places a view by the model origin; shift it so the part's centre lands on the wanted spot."""
    c = [UF.View.MapModelToDrawing(view.Tag, [x, y, z]) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    mid = [(min(p[i] for p in c) + max(p[i] for p in c)) / 2 for i in (0, 1)]
    ref = view.GetDrawingReferencePoint()
    view.SetDrawingReferencePoint(NXOpen.Point3d(ref.X + at[0] - mid[0], ref.Y + at[1] - mid[1], 0.0))


def base_view(part, model_view, num, den, at):
    b = part.DraftingViews.CreateBaseViewBuilder(NXOpen.Drawings.BaseView.Null)
    try:
        b.SelectModelView.SelectedView = next(v for v in part.ModelingViews if v.Name == model_view)
        b.Scale.Numerator, b.Scale.Denominator = float(num), float(den)
        b.Placement.Placement.SetValue(NXOpen.TaggedObject.Null, part.Views.WorkView, at)
        return b.Commit()
    finally:
        b.Destroy()


def projected_view(part, parent, num, den, at):
    b = part.DraftingViews.CreateProjectedViewBuilder(NXOpen.Drawings.ProjectedView.Null)
    try:
        b.Parent.View.Value = parent
        scale = b.Style.ViewStyleGeneral.Scale                # otherwise NX starts at 1:1
        scale.Numerator, scale.Denominator = float(num), float(den)
        b.Placement.Placement.SetValue(NXOpen.TaggedObject.Null, part.Views.WorkView, at)
        return b.Commit()
    finally:
        b.Destroy()


def section_view(part, sheet, parent, num, den, vertical, at_model, place):
    """Section along a horizontal or vertical line of the parent view."""
    cut = UF.View.MapModelToDrawing(parent.Tag, [float(at_model[0]), float(at_model[1]), 0.0])
    o = NXOpen.UF.Drf.Object()
    o.ObjectTag, o.ObjectViewTag, o.ObjectAssocType = 0, parent.Tag, NXOpen.UF.Drf.AssocType.DWG_POS
    o.AssocDwgPos = [float(cut[0]), float(cut[1])]
    step, arrow = ([0.0, 1.0, 0.0], [-1.0, 0.0, 0.0]) if vertical else ([1.0, 0.0, 0.0], [0.0, 1.0, 0.0])
    tag = UF.Draw.CreateSimpleSxview(sheet.Tag, num / den, step, arrow, parent.Tag, o, [float(place[0]), float(place[1])])
    return next(v for v in sheet.GetDraftingViews() if v.Tag == tag)


def letter_section(part, view, letter, at):
    b = part.DraftingViews.CreateSectionViewBuilder(view)
    try:
        b.ViewStyle.ViewCommonViewLabel.Letter = letter
        b.Commit()
    finally:
        b.Destroy()
    leader_note(part, view, ["SECTION %s-%s" % (letter, letter)], [], at)


def detail_view(part, parent, corners, num, at, letter):
    b = part.DraftingViews.CreateDetailViewBuilder(NXOpen.Drawings.DetailView.Null)
    try:
        b.Type = b.Types.RectangleByCorners
        b.Parent.View.Value = parent
        p = [part.Points.CreatePoint(NXOpen.Point3d(float(c[0]), float(c[1]), 0.0)) for c in corners]
        b.BoundaryPoint1, b.BoundaryPoint2 = p
        b.LabelOnParent = b.LabelOnParentType.LabelOnBoundary
        b.Style.ViewCommonViewLabel.Letter = letter
        b.Scale.Numerator, b.Scale.Denominator = float(num), 1.0
        b.Origin.Placement.SetValue(NXOpen.TaggedObject.Null, part.Views.WorkView, NXOpen.Point3d(float(at[0]), float(at[1]), 0.0))
        return b.Commit()
    finally:
        b.Destroy()


def dash_hidden_lines(part, view):
    b = part.DraftingViews.CreateBaseViewBuilder(view)
    try:
        b.Style.ViewStyleHiddenLines.HiddenLine = True
        b.Style.ViewStyleHiddenLines.Font = NXOpen.Preferences.Font.Dashed
        b.Commit()
    finally:
        b.Destroy()


def leader_note(part, view, lines, targets, at):
    """Note with an arrow to each (curve, model point)."""
    b = part.Annotations.CreateDraftingNoteBuilder(NXOpen.Annotations.SimpleDraftingAid.Null)
    try:
        b.Text.TextBlock.SetText(lines)
        for curve, point in targets:
            l = part.Annotations.CreateLeaderData()
            l.StubSide = NXOpen.Annotations.LeaderSide.Inferred
            b.Leader.Leaders.Append(l)
            l.Leader.SetValue(curve, view, point)
        b.Origin.Origin.SetValue(NXOpen.TaggedObject.Null, NXOpen.View.Null, NXOpen.Point3d(float(at[0]), float(at[1]), 0.0))
        return b.Commit()
    finally:
        b.Destroy()


def append_text(dim, before="", after=""):
    if before or after:
        t = dim.GetAppendedText()
        if before:
            t.SetBeforeText([before])
        if after:
            t.SetAfterText([after])
        dim.SetAppendedText(t)


def delete(objects):
    S.UpdateManager.AddObjectsToDeleteList(objects)
    S.UpdateManager.DoUpdate(S.SetUndoMark(NXOpen.Session.MarkVisibility.Invisible, "del"))


def view_geometry(view):
    """Edges shown in a view: (drafting curve, edge, sheet end points, model end points)."""
    out, seen = [], set()
    for body in view.DraftingBodies:
        for curve in body.DraftingCurves:
            info = curve.GetDraftingCurveInfo()
            for e in (info.GetParents() if info else []):
                if isinstance(e, NXOpen.Edge) and e.Tag not in seen:
                    seen.add(e.Tag)
                    ends = [p for p in e.GetVertices()]
                    flat = [UF.View.MapModelToDrawing(view.Tag, [p.X, p.Y, p.Z]) for p in ends]
                    out.append((curve, e, flat, ends))
    return out


def spread(wanted, gap):
    """Label positions closest to the wanted ones that keep the gap (wanted must be sorted)."""
    blocks = []
    for i, w in enumerate(wanted):
        blocks.append([w - i * gap, 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            b, a = blocks.pop(), blocks.pop()
            blocks.append([(a[0] * a[1] + b[0] * b[1]) / (a[1] + b[1]), a[1] + b[1]])
    flat = [b[0] for b in blocks for _ in range(b[1])]
    return [v + i * gap for i, v in enumerate(flat)]


def pick_readable(found, gap, limit):
    """Most important positions first, on the nearer side of the view, as long as the labels fit.
    Returns [(item, side, label position)]; item[1] = sheet position, item[6] = preferred side."""
    sides = ([], [])
    for item in sorted(found, key=lambda v: -v[0]):
        if any(abs(item[1] - v[1]) < 1.2 for s in sides for v in s):
            continue                        # as good as the same place on the sheet
        if len(sides[0]) + len(sides[1]) >= limit:
            break
        for side in (item[6], 1 - item[6]):
            trial = sorted(sides[side] + [item], key=lambda v: v[1])
            if all(abs(p - v[1]) <= MAX_SHIFT for p, v in zip(spread([v[1] for v in trial], gap), trial)):
                sides[side][:] = trial
                break
    return [(v, s, p) for s in (0, 1) for v, p in zip(sides[s], spread([v[1] for v in sides[s]], gap))]


def check_square(view):
    """Every model axis must run along a sheet axis or point at the viewer; a tilted view shows false sizes."""
    m = view.Matrix
    if any(min(abs(v), abs(abs(v) - 1)) > 1e-4 for v in (m.Xx, m.Xy, m.Xz, m.Yx, m.Yy, m.Yz)):
        raise RuntimeError("view %s is not square to the part" % view.Name)


def tool_class():
    path = os.path.join(HERE, "settings.txt")
    if not os.path.isfile(path):
        raise SystemExit("settings.txt is missing next to convert.py; it must contain: TOOL_CLASS = CT")
    with open(path, encoding="utf-8-sig") as f:
        found = re.search(r"^\s*TOOL_CLASS\s*=\s*(\w+)", f.read(), re.M | re.I)
    value = found[1].upper() if found else ""
    if value not in CLASSES:
        raise SystemExit("settings.txt: TOOL_CLASS must be CT, NCT or PROTO")
    return value


def tolerance(ends, cls):
    """(upper, lower) for a size between coloured faces, or None if a colour gives no rule.
    ends: (colour, outward) per face; outward is True where removing steel makes the size smaller."""
    if not ends or any(c not in COLOURS for c, _ in ends):
        return None
    k = CLASSES.index(cls)
    rules = [(COLOURS[c][0], COLOURS[c][1][k], outward) for c, outward in ends]
    loose = [v for kind, v, _ in rules if kind == "+-"]
    if loose:                                   # a size cannot be tighter than its loosest face allows
        return float(max(loose)), -float(max(loose))
    removal = rules
    up = sum(v for _, v, outward in removal if not outward)
    low = sum(v for _, v, outward in removal if outward)
    total = [v for kind, v, _ in removal if kind == "once"]
    if total:                                   # a total allowance is not doubled for two faces
        up, low = min(up, min(total)), min(low, min(total))
    return float(up), -float(low)


def tightest(colours, cls):
    known = [c for c in colours if c in COLOURS]
    return min(known, key=lambda c: COLOURS[c][1][CLASSES.index(cls)]) if len(known) == len(colours) else None


def apply_tolerance(dim, tol):
    T = NXOpen.Annotations.ToleranceType
    up, low = tol
    decimals = max(len(("%.4f" % abs(v)).rstrip("0").split(".")[1]) for v in tol)
    if low == 0:
        kind = T.UnilateralAbove
    elif up == 0:
        kind = T.UnilateralBelow
    else:
        kind = T.BilateralOneLine if up == -low else T.BilateralTwoLines
    try:
        dim.ToleranceType = kind
        dim.ToleranceDecimalPlaces = dim.MetricToleranceDecimalPlaces = decimals      # the first one sets the printed text
        dim.UpperMetricToleranceValue, dim.LowerMetricToleranceValue = up, low
        if decimals > 2:
            dim.NominalDecimalPlaces = 3
        if dim.ToleranceDecimalPlaces != decimals or abs(dim.UpperMetricToleranceValue - up) > 1e-6 or abs(dim.LowerMetricToleranceValue - low) > 1e-6:
            raise RuntimeError("NX did not accept the tolerance")
    except Exception:
        dim.ToleranceType = getattr(T, "NotSet")          # no tolerance rather than a wrong one
        raise


PLACED = [((1, 0, 0), (0, 1, 0), (0, 0, 1))]      # how the part is turned on this drawing
NORMALS = {}                                       # face tag -> direction; cleared per part, because NX reuses tags


def wall(face, direction):
    """+1 / -1 if the face is flat and square to the direction (up to 11 degrees of draft), else 0."""
    solid = face.Prototype if face.IsOccurrence else face
    if face.Tag not in NORMALS:
        kind, _, normal, box, _, _, _ = UF.Modeling.AskFaceData(solid.Tag)
        if kind != 22:                          # UF: 22 = plane; imported flat faces can be freeform
            size = sorted(box[i + 3] - box[i] for i in range(3))
            normal = None
            if size[0] < 0.001 < size[1]:
                u0, u1, v0, v1 = UF.Modeling.AskFaceUvMinmax(solid.Tag)
                normal = list(UF.Modeling.AskFaceProps(solid.Tag, [(u0 + u1) / 2, (v0 + v1) / 2])[5])
        NORMALS[face.Tag] = turned(PLACED[0], normal) if normal else None
    normal = NORMALS[face.Tag]
    along = sum(a * b for a, b in zip(normal, direction)) if normal else 0
    return 0 if abs(along) < 0.98 else (1 if along > 0 else -1)


def ordinate(part, view, origin, target, snap, axis, at):
    """One ordinate dimension. axis 0 = distance along the sheet's X, 1 = along Y.
    origin is (object, point, snap) for a new origin, or an existing origin dimension."""
    zero = NXOpen.Point3d(0.0, 0.0, 0.0)
    before = {d.Tag for d in part.Dimensions}
    b = part.Dimensions.CreateOrdinateDimensionBuilder(NXOpen.Annotations.OrdinateDimension.Null)
    try:
        b.Type = NXOpen.Annotations.BaseOrdinateDimensionBuilderTypes.SingleDimension
        b.Baseline.ActivateBaseline, b.Baseline.ActivatePerpendicular = axis == 1, axis == 0
        if isinstance(origin, tuple):
            b.OrdinateOrigin.SetValue(origin[2], origin[0], view, origin[1], None, None, zero)
        else:
            b.OrdinateOrigin.SetValue(origin, view, origin.AnnotationOrigin)
        b.SecondAssociativities.SetValue(snap, target[0], view, target[1], None, None, zero)
        b.HorizontalInferredMarginLocation = at
        b.VerticalInferredMarginLocation = at
        b.Commit()
    finally:
        b.Destroy()
    new = [d for d in part.Dimensions if d.Tag not in before]
    dim = next((d for d in new if not isinstance(d, NXOpen.Annotations.OrdinateOriginDimension)), None)
    if dim is None:
        raise RuntimeError("NX created no dimension")
    return dim, next((d for d in new if isinstance(d, NXOpen.Annotations.OrdinateOriginDimension)), origin)


def overall(part, view, a, b_, axis, at):
    """Total size between two outermost points."""
    Method = NXOpen.Annotations.DimensionMeasurementBuilder.MeasurementMethod
    zero = NXOpen.Point3d(0.0, 0.0, 0.0)
    before = {d.Tag for d in part.Dimensions}
    b = part.Dimensions.CreateRapidDimensionBuilder(NXOpen.Annotations.Dimension.Null)
    try:
        b.Measurement.Method = Method.Horizontal if axis == 0 else Method.Vertical
        b.FirstAssociativity.SetValue(a[3], a[1], view, a[2], None, None, zero)
        b.SecondAssociativity.SetValue(b_[3], b_[1], view, b_[2], None, None, zero)
        b.Origin.Origin.SetValue(None, NXOpen.View.Null, at)
        b.Commit()
    finally:
        b.Destroy()
    dim = next(d for d in part.Dimensions if d.Tag not in before)
    dim.AnnotationOrigin = at
    return dim


def diameter(part, view, curve, point, at):
    before = {d.Tag for d in part.Dimensions}
    b = part.Dimensions.CreateRadialDimensionBuilder(NXOpen.Annotations.Dimension.Null)
    try:
        b.Measurement.Method = NXOpen.Annotations.DimensionMeasurementBuilder.MeasurementMethod.Diametral
        b.FirstAssociativity.SetValue(curve, view, point)
        b.Origin.Origin.SetValue(None, NXOpen.View.Null, at)
        b.Commit()
    finally:
        b.Destroy()
    return next(d for d in part.Dimensions if d.Tag not in before)


class Sheet:
    """What is already on the drawing, so that nothing is dimensioned twice."""
    def __init__(self, part, cls, scale, lo, hi, datum):
        self.part, self.cls, self.scale, self.lo, self.hi = part, cls, scale, lo, hi
        self.datum = datum                      # per model axis: 0 = measured from the low end, 1 = high end
        self.levels = [set(), set(), set()]     # ordinate values per model axis
        self.overall, self.radii, self.chamfers, self.angles, self.holes = set(), set(), set(), set(), set()
        self.made = self.skipped = self.failed = self.toleranced = self.plain = 0
        self.errors, self.wire_cut = [], False

    def problem(self, what, ex):
        self.failed += 1
        if len(self.errors) < 4:
            self.errors.append("%s: %s" % (what, ex))

    def finish(self, dim, ends=(), before="", after=""):
        append_text(dim, before, after)
        tol = tolerance(ends, self.cls)
        if tol:
            apply_tolerance(dim, tol)
            self.toleranced += 1
        else:
            self.plain += 1
        self.made += 1


def text_box(dim):
    """(left, bottom, right, top) of the label on the sheet."""
    (x, y, _), length, height = UF.Drf.AskAnnotationTextBox(dim.Tag)
    upright = isinstance(dim, (NXOpen.Annotations.HorizontalOrdinateDimension, NXOpen.Annotations.VerticalDimension))
    return (x, y, x + height, y + length) if upright else (x, y - height, x + length, y)


def settle(part, dim):
    """Move the label to the nearest place where it does not cover another one."""
    others = [text_box(d) for d in part.Dimensions if d.Tag != dim.Tag]
    home = dim.AnnotationOrigin
    steps = sorted(((dx, dy) for dx in range(-32, 33, 8) for dy in range(-32, 33, 8)), key=lambda s: math.hypot(*s))
    for dx, dy in steps:
        dim.AnnotationOrigin = NXOpen.Point3d(home.X + dx, home.Y + dy, 0.0)
        a = text_box(dim)
        if not any(min(a[2], b[2]) - max(a[0], b[0]) > -1 and min(a[3], b[3]) - max(a[1], b[1]) > -1 for b in others):
            return
    dim.AnnotationOrigin = home


def linear(part, view, a, b_, method, at):
    """Dimension between two (curve, model point, snap); method as in NX's rapid dimension."""
    zero = NXOpen.Point3d(0.0, 0.0, 0.0)
    before = {d.Tag for d in part.Dimensions}
    b = part.Dimensions.CreateRapidDimensionBuilder(NXOpen.Annotations.Dimension.Null)
    try:
        b.Measurement.Method = getattr(NXOpen.Annotations.DimensionMeasurementBuilder.MeasurementMethod, method)
        b.FirstAssociativity.SetValue(a[2], a[0], view, a[1], None, None, zero)
        b.SecondAssociativity.SetValue(b_[2], b_[0], view, b_[1], None, None, zero)
        b.Origin.Origin.SetValue(None, NXOpen.View.Null, at)
        b.Commit()
    finally:
        b.Destroy()
    dim = next(d for d in part.Dimensions if d.Tag not in before)
    dim.AnnotationOrigin = at
    return dim


def round_size(part, view, curve, point, at, method):
    before = {d.Tag for d in part.Dimensions}
    b = part.Dimensions.CreateRadialDimensionBuilder(NXOpen.Annotations.Dimension.Null)
    try:
        b.Measurement.Method = getattr(NXOpen.Annotations.DimensionMeasurementBuilder.MeasurementMethod, method)
        b.FirstAssociativity.SetValue(curve, view, point)
        b.Origin.Origin.SetValue(None, NXOpen.View.Null, at)
        b.Commit()
    finally:
        b.Destroy()
    dim = next(d for d in part.Dimensions if d.Tag not in before)
    prefs = dim.GetDimensionPreferences()
    prefs.TextOrientation = NXOpen.Annotations.TextOrientation.Horizontal
    dim.SetDimensionPreferences(prefs)
    dim.AnnotationOrigin = at
    return dim


def angle_size(part, view, slanted, straight, at, degrees):
    """Angle between two (curve, end points); the picked ends decide the sector, so try all four."""
    for i, j in ((0, 0), (0, 1), (1, 0), (1, 1)):
        before = {d.Tag for d in part.Dimensions}
        b = part.Dimensions.CreateMinorAngularDimensionBuilder(NXOpen.Annotations.BaseAngularDimension.Null)
        try:
            b.FirstAssociativity.SetValue(slanted[0], view, slanted[1][i])
            b.SecondAssociativity.SetValue(straight[0], view, straight[1][j])
            b.Origin.Origin.SetValue(None, NXOpen.View.Null, at)
            b.Commit()
        finally:
            b.Destroy()
        dim = next(d for d in part.Dimensions if d.Tag not in before)
        if abs(dim.ComputedSize - degrees) < 0.01:
            return dim
        delete([dim])
    return None


def stagger(dim, at):
    """Move an ordinate label sideways; NX then draws the line with a dogleg."""
    prefs = dim.GetDimensionPreferences()
    o = prefs.GetOrdinateDimensionPreferences()
    o.DoglegCreationOption = NXOpen.Annotations.OrdinateDoglegCreationOption.Yes
    prefs.SetOrdinateDimensionPreferences(o)
    dim.SetDimensionPreferences(prefs)
    dim.AnnotationOrigin = at


def times(n):
    return "(%dX)" % n if 1 < n <= 6 else "(TYP)" if n > 6 else ""


def dimension_view(ctx, view, kind):
    """Everything readable that is not on the sheet yet: ordinates from the datum corner, overall sizes,
    hole diameters, radii, chamfers and angles."""
    part, scale = ctx.part, ctx.scale
    Snap, Kind = NXOpen.InferSnapType.SnapType, NXOpen.Edge.EdgeType
    m = view.Matrix
    sheet_axes = ((m.Xx, m.Xy, m.Xz), (m.Yx, m.Yy, m.Yz))
    model = [max(range(3), key=lambda i: abs(a[i])) for a in sheet_axes]        # model axis along each sheet axis
    sign = [1 if sheet_axes[a][model[a]] > 0 else -1 for a in (0, 1)]
    walls = ([], [])                        # per sheet axis: (position, colour, which way the face looks)
    outer, lines, circles, rims, arcs = [], [], [], [], []
    for curve, edge, flat, ends in view_geometry(view):
        outer += [(f, curve, p) for f, p in zip(flat, ends)]
        for face in edge.GetFaces():
            for axis in (0, 1):
                way = wall(face, sheet_axes[axis])
                if way:
                    walls[axis].extend((f[axis], face.Color, way) for f in flat)
        if edge.SolidEdgeType == Kind.Linear:
            lines.append((curve, flat, ends, edge))
        elif edge.SolidEdgeType == Kind.Circular:
            arc = UF.Eval.AskArc(UF.Eval.Initialize2(edge.Tag))
            c, r = list(arc.Center), arc.Radius
            q = [UF.View.MapModelToDrawing(view.Tag, [c[i] + r * a[i] for i in range(3)]) for a in (arc.XAxis, arc.YAxis)]
            f = UF.View.MapModelToDrawing(view.Tag, c)
            face_on = all(abs(math.hypot(p[0] - f[0], p[1] - f[1]) - r * scale) < 0.01 for p in q)
            full = arc.Limits[1] - arc.Limits[0] > 6.28
            if face_on and full:
                circles.append((curve, f, NXOpen.Point3d(*c), r, edge))
            elif face_on:
                arcs.append((curve, f, r, flat, ends, edge))
            else:
                half = [math.hypot(q[0][i] - f[i], q[1][i] - f[i]) for i in (0, 1)]
                for axis in (0, 1):
                    if half[axis] < 0.01 and half[1 - axis] > 0.25:
                        rims.append((axis, curve, f, NXOpen.Point3d(*c), half[1 - axis], edge))
    corner = [UF.View.MapModelToDrawing(view.Tag, list(p)) for p in (ctx.lo, ctx.hi)]
    x0, x1 = sorted(c[0] for c in corner)
    y0, y1 = sorted(c[1] for c in corner)
    low, high = (x0, y0), (x1, y1)
    centre = ((x0 + x1) / 2, (y0 + y1) / 2)
    points = [(f, c, p, Snap.End) for f, c, p in outer] + [(c[1], c[0], c[2], Snap.Center) for c in circles] + \
             [(r[2], r[1], r[3], Snap.Center) for r in rims]
    if not points:
        return
    zero = []                               # sheet position of the datum per sheet axis
    for a in (0, 1):
        at_high = ctx.datum[model[a]] == (1 if sign[a] > 0 else 0)
        zero.append(high[a] if at_high else low[a])

    def near(a, b):
        return abs(a - b) < 0.005 * scale

    def face_at(axis, pos, out, way=0):
        """(colour, outward) of the wall at one end of a size; out is the direction away from the other end."""
        here = [(c, w) for q, c, w in walls[axis] if near(q, pos)]
        for w in ([way] if way else [out, -out]):
            colours = {c for c, k in here if k == w}
            if colours:
                return tightest(colours, ctx.cls), w == out
        return None, True

    def star(axis, pos, way):
        return "*" if way and any(c in MATCHING and w == way and near(q, pos) for q, c, w in walls[axis]) else ""

    for axis in (0, 1):
        other, levels = 1 - axis, ctx.levels[model[axis]]
        starts = [p for p in points if near(p[0][axis], zero[axis])]
        if starts:
            start = min(starts, key=lambda p: abs(p[0][other] - zero[other]))
        else:                               # e.g. a round part: measure from its centre line
            start = min(points, key=lambda p: abs(p[0][axis] - zero[axis]))
            levels = set()
        base = start[0][axis]
        found = {}
        def offer(weight, pos, curve, point, snap, edge, across, note=""):
            key = round(abs(pos - base) / scale, 2)
            if key < 0.006 or key in levels or (near(pos, low[axis] + high[axis] - zero[axis]) and starts):
                return
            old = found.get(key)
            if old is None or weight > old[0]:
                found[key] = [weight, pos, curve, point, snap, edge, 1 if across > centre[other] else 0, note, set()]
            if note == "(CEN)":
                found[key][8].add(round(across, 1))
        for curve, flat, ends, edge in lines:
            length = abs(flat[0][other] - flat[1][other])
            if abs(flat[0][axis] - flat[1][axis]) < 0.01:
                if length >= MIN_EDGE:
                    mid = (flat[0][other] + flat[1][other]) / 2
                    k = (max if mid > centre[other] else min)((0, 1), key=lambda i: flat[i][other])
                    colours = {q.Color for q in edge.GetFaces() if wall(q, sheet_axes[axis])}
                    rank = 3 if colours & set(MATCHING) else 1.5 if STEEL in colours else 1
                    offer(rank * length, flat[k][axis], curve, ends[k], Snap.End, edge, mid)
            elif length >= 10:              # ends of a slanted edge: theoretical intersections
                for f, p in zip(flat, ends):
                    offer(length / 4, f[axis], curve, p, Snap.End, None, f[other], "(INT)")
        for a, curve, f, c, h, edge in rims:
            if a == axis:
                offer(2 * h, f[axis], curve, c, Snap.Center, edge, f[other])
        for curve, f, c, r, _ in circles:
            offer(1000 + r, f[axis], curve, c, Snap.Center, None, f[other], "(CEN)")
        ends = [p for p in starts if math.dist(p[0][:2], start[0][:2]) > 0.5]
        if found and ends:                  # show the datum itself as 0.000
            p = max(ends, key=lambda p: abs(p[0][other] - start[0][other]))
            found[0.0] = [1e9, base, p[1], p[2], p[3], None, 1 if zero[other] == high[other] else 0, "", set()]
        keep = pick_readable(found.values(), LABEL_GAP, MAX_PER_AXIS[kind])
        ctx.skipped += len(found) - len(keep)
        origin = start[1:4]
        for v, side, label in keep:
            lane = (high[other] + 17) if side else (low[other] - 17)
            straight, at = [NXOpen.Point3d(p, lane, 0.0) if axis == 0 else NXOpen.Point3d(lane, p, 0.0) for p in (v[1], label)]
            try:
                dim, origin = ordinate(part, view, origin, (v[2], v[3]), v[4], axis, straight)
                dim.AnnotationOrigin = straight
                away = 1 if v[1] > base else -1
                way = next((w for w in (wall(q, sheet_axes[axis]) for q in (v[5].GetFaces() if v[5] else [])) if w), 0)
                ends = [face_at(axis, base, -away), face_at(axis, v[1], away, way)] if way else []
                note = " ".join(x for x in (v[7], times(len(v[8])), star(axis, v[1], way)) if x)
                ctx.finish(dim, ends, after=note)
                if abs(label - v[1]) > 0.3:
                    stagger(dim, at)
                if v[1] == base:
                    dim.NominalDecimalPlaces = 3
                levels.add(round(abs(v[1] - base) / scale, 2))
            except Exception as ex:
                ctx.problem("ordinate in %s" % view.Name, ex)

    for axis in (0, 1):
        i = model[axis]
        a, b = min(outer, key=lambda p: p[0][axis], default=None), max(outer, key=lambda p: p[0][axis], default=None)
        if i in ctx.overall or not a or b[0][axis] - a[0][axis] < 1:
            continue
        true = ctx.hi[i] - ctx.lo[i]
        at = NXOpen.Point3d(centre[0], min(y1 + 74, 597.0), 0.0) if axis == 0 else NXOpen.Point3d(x0 - 69, centre[1], 0.0)
        try:
            dim = linear(part, view, a[1:3] + (Snap.End,), b[1:3] + (Snap.End,), "Horizontal" if axis == 0 else "Vertical", at)
            if abs(dim.ComputedSize - true) > 0.01:
                delete([dim])               # never leave a false size on the sheet
                continue
            mark = "*" if star(axis, a[0][axis], -1) or star(axis, b[0][axis], 1) else ""
            ctx.finish(dim, [face_at(axis, a[0][axis], -1), face_at(axis, b[0][axis], 1)], after=mark)
            ctx.overall.add(i)
        except Exception as ex:
            ctx.problem("overall size in %s" % view.Name, ex)

    used = {}                               # labels per corner; the corners are clear of the ordinates
    if kind == "top" and ctx.wire_cut:
        used[(1, -1)] = 2                   # room for the wire-cut note
    def corner_spot(f):
        for c in sorted(((sx, sy) for sx in (-1, 1) for sy in (-1, 1)),
                        key=lambda c: math.dist(f[:2], (x1 if c[0] > 0 else x0, y1 if c[1] > 0 else y0))):
            n = used.get(c, 0)
            if n < 5:
                used[c] = n + 1
                return NXOpen.Point3d(x1 + 40 if c[0] > 0 else x0 - 60, y1 + 12 + 8 * n if c[1] > 0 else y0 - 12 - 8 * n, 0.0)
        raise RuntimeError("no room left for the label")

    if kind != "section":
        sizes = {}
        for c in circles:                   # holes of one size but different tolerance are shown separately
            ends = []
            for q in c[4].GetFaces():
                kind, _, _, _, radius, _, sense = UF.Modeling.AskFaceData((q.Prototype if q.IsOccurrence else q).Tag)
                if kind == 16 and abs(radius - c[3]) < 0.001:              # the hole's or pin's own wall
                    ends = [(q.Color, sense > 0)] * 2                       # both sides of the diameter
            key = (round(c[3], 3), tolerance(ends, ctx.cls))
            sizes.setdefault(key, [c, ends, set()])[2].add((round(c[1][0], 1), round(c[1][1], 1)))
        new = [k for k in sorted(sizes, key=lambda k: -k[0]) if k not in ctx.holes]
        ctx.skipped += max(0, len(new) - MAX_DIAMETERS)
        for key in new[:MAX_DIAMETERS]:
            c, ends, places = sizes[key]
            try:
                dim = round_size(part, view, c[0], c[2], corner_spot(c[1]), "Diametral")
                ctx.finish(dim, ends, after=times(len(places)))
                ctx.holes.add(key)
            except Exception as ex:
                ctx.problem("diameter in %s" % view.Name, ex)
    if kind == "section":
        return

    def outside(f):
        return -max(abs(f[0] - centre[0]) / (x1 - x0), abs(f[1] - centre[1]) / (y1 - y0))

    groups = {}
    for curve, f, r, flat, ends, edge in arcs:
        if r * scale >= 0.8:
            groups.setdefault(round(r, 2), {})[(round(f[0], 1), round(f[1], 1))] = (curve, flat, ends)
    new = [r for r in groups if r not in ctx.radii]
    for r in sorted(new, key=lambda r: -len(groups[r]))[:3]:
        curve, flat, ends = min(groups[r].values(), key=lambda g: outside(g[1][0]))
        try:
            dim = round_size(part, view, curve, ends[0], corner_spot(flat[0]), "Radial")
            if abs(dim.ComputedSize - r) > 0.006:
                delete([dim])
                continue
            ctx.finish(dim, after=times(len(groups[r])))
            settle(part, dim)
            ctx.radii.add(r)
        except Exception as ex:
            ctx.problem("radius in %s" % view.Name, ex)

    bevels, slopes = {}, {}
    for curve, flat, ends, edge in lines:
        dx, dy = abs(flat[0][0] - flat[1][0]), abs(flat[0][1] - flat[1][1])
        if min(dx, dy) < 0.02:
            continue
        spot = (round((flat[0][0] + flat[1][0]) / 2, 1), round((flat[0][1] + flat[1][1]) / 2, 1))
        if abs(dx - dy) < 0.01:
            if dx >= 0.8:
                bevels.setdefault(round(dx / scale, 2), {})[spot] = (curve, flat, ends)
        elif math.hypot(dx, dy) >= 8 and min(dx, dy) > 0.007 * max(dx, dy):   # under 0.4 degrees is left to the 3D model
            steep = dy > dx
            degrees = math.degrees(math.atan2(min(dx, dy), max(dx, dy)))
            slopes.setdefault(round(degrees, 2), {})[spot] = (curve, flat, ends, steep, degrees)
    for size in sorted((s for s in bevels if s not in ctx.chamfers), key=lambda s: -len(bevels[s]) * s)[:3]:
        spot = min(bevels[size], key=outside)
        curve, flat, ends = bevels[size][spot]
        try:
            dim = linear(part, view, (curve, ends[0], Snap.End), (curve, ends[1], Snap.End), "Horizontal", corner_spot(spot))
            if abs(dim.ComputedSize - size) > 0.006:
                delete([dim])
                continue
            ctx.finish(dim, before="CH", after=" ".join(x for x in ("x45<$s>", times(len(bevels[size]))) if x))
            ctx.chamfers.add(size)
        except Exception as ex:
            ctx.problem("chamfer in %s" % view.Name, ex)
    for key in sorted((s for s in slopes if s not in ctx.angles), key=lambda s: -len(slopes[s]))[:3]:
        if any(abs(key - a) < 0.05 for a in ctx.angles):
            continue                        # the same slope, measured on another edge
        spot = min(slopes[key], key=outside)
        curve, flat, ends, steep, degrees = slopes[key][spot]
        axis = 0 if steep else 1
        level = [l for l in lines if abs(l[1][0][axis] - l[1][1][axis]) < 0.01 and abs(l[1][0][1 - axis] - l[1][1][1 - axis]) > 3]
        if not level:
            continue
        reach = 14 + 12 * len(ctx.angles)   # keeps neighbouring angles apart
        away = math.atan2(spot[1] - centre[1], spot[0] - centre[0])
        beside = NXOpen.Point3d(spot[0] + reach * math.cos(away), spot[1] + reach * math.sin(away), 0.0)
        ref = min(level, key=lambda l: min(math.dist(p[:2], q[:2]) for p in l[1] for q in flat))
        try:
            dim = angle_size(part, view, (curve, ends), (ref[0], ref[2]), beside, degrees)
            if dim:
                ctx.finish(dim, after=times(len(slopes[key])))
                settle(part, dim)
                ctx.angles.add(key)
        except Exception as ex:
            ctx.problem("angle in %s" % view.Name, ex)


def pocket_details(ctx, parent, holes, area):
    """Enlarged view with width and height for each different pocket."""
    Snap = NXOpen.InferSnapType.SnapType
    kinds = {}
    for h in holes:
        if not h[0] and h[5]:
            kinds.setdefault((round(h[3], 2), round(h[4], 2)), []).append(h)
    chosen = sorted(kinds.values(), key=lambda g: -g[0][3] * g[0][4])[:MAX_DETAILS]
    ctx.skipped += len(kinds) - len(chosen)
    if not chosen:
        return
    x_next = area[0]
    for i, group in enumerate(chosen):
        _, x, y, w, h, _ = group[0]
        room = 1.12
        k = next((n for n, d in SCALES if n <= 10 and d == 1 and w * n * room <= 95 and h * n * room <= area[3] - area[1] - 40), 1)
        if x_next + w * k + 34 > area[2]:
            ctx.skipped += len(chosen) - i
            break
        at = (x_next + 26 + w * k / 2, (area[1] + area[3]) / 2 + 3)
        x_next += w * k + 42
        try:
            corners = [UF.View.MapModelToDrawing(parent.Tag, [x + s * w * room / 2, y + s * h * room / 2, 0.0]) for s in (-1, 1)]
            v = detail_view(ctx.part, parent, corners, k, at, "DEFGH"[i])
        except Exception as ex:
            ctx.problem("detail view", ex)
            continue
        mid = UF.View.MapModelToDrawing(v.Tag, [x, y, 0.0])
        inside = []
        for curve, edge, flat, ends in view_geometry(v):
            if all(abs(f[0] - mid[0]) <= w * k / 2 + 0.05 and abs(f[1] - mid[1]) <= h * k / 2 + 0.05 for f in flat):
                inside += [(f, curve, p, edge) for f, p in zip(flat, ends)]
        for axis, size in ((0, w), (1, h)):
            try:
                a, b = min(inside, key=lambda p: p[0][axis]), max(inside, key=lambda p: p[0][axis])
                place = NXOpen.Point3d(mid[0], mid[1] + h * k / 2 + 9, 0.0) if axis == 0 else NXOpen.Point3d(mid[0] - w * k / 2 - 12, mid[1], 0.0)
                dim = linear(ctx.part, v, a[1:3] + (Snap.End,), b[1:3] + (Snap.End,), ("Horizontal", "Vertical")[axis], place)
                if abs(dim.ComputedSize - size) > 0.01:
                    delete([dim])
                    raise RuntimeError("size %.3f does not match the pocket" % size)
                d = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0)][axis]
                ends = []
                for p, way in ((a, 1), (b, -1)):            # pocket walls look inwards
                    colours = {q.Color for r in inside if abs(r[0][axis] - p[0][axis]) < 0.02 for q in r[3].GetFaces() if wall(q, d) == way}
                    ends.append((tightest(colours, ctx.cls) if colours else None, False))
                ctx.finish(dim, ends, after=times(len(group)) if axis == 0 else "")
            except Exception as ex:
                ctx.problem("pocket size", ex)


def wire_cut_note(ctx, view, pockets):
    corners = [UF.View.MapModelToDrawing(view.Tag, list(p)) for p in (ctx.lo, ctx.hi)]
    targets = []
    lines = [(c, flat, ends) for c, edge, flat, ends in view_geometry(view) if len(ends) == 2 and STEEL in {f.Color for f in edge.GetFaces()}]
    for _, x, y, w, h, _ in pockets[:5]:
        on = [(c, p) for c, flat, ends in lines for p in ends if abs(abs(p.X - x) - w / 2) < 0.01 and abs(p.Y - y) <= h / 2 + 0.01]
        targets += on[:1]
    each = COLOURS[STEEL][1][CLASSES.index(ctx.cls)]
    try:
        leader_note(ctx.part, view, ["WIRE CUT POCKET TOLERANCE OF", "OVERALL +%gmm (STEEL REMOVAL)" % (2 * each)], targets,
                    (max(c[0] for c in corners) + 50, min(c[1] for c in corners) - 16))
    except Exception as ex:
        ctx.problem("wire-cut note", ex)


def area_notes(ctx, view, box, sharp_below):
    """MATCHING AREA, PART AREA and KEEP SHARP with arrows to the coloured faces."""
    green, orange = [], []
    for curve, edge, flat, ends in view_geometry(view):
        colours = {f.Color for f in edge.GetFaces()}
        size = math.dist(flat[0][:2], flat[1][:2]) if len(flat) == 2 else 0
        if size < 1:
            continue
        mid = (flat[0], curve, ends[0], size)
        if colours & set(MATCHING):
            green.append(mid)
        elif colours & set(PART_AREA):
            orange.append(mid)

    def pick(found, n):
        out = []
        for f in sorted(found, key=lambda x: -x[3]):
            if len(out) < n and all(math.dist(f[0][:2], o[0][:2]) > 12 for o in out):
                out.append(f)
        return [(c, p) for _, c, p, _ in out]
    width = box[2] - box[0]
    sharp = (box[0] + width / 2, box[1] - 5) if sharp_below else (box[0] + 8, box[3] + 30)
    for text, found, at in (("MATCHING AREA*", green, (box[0] + 8, box[3] + 20)),
                            ("PART AREA", orange, (box[0] + width * 0.85, box[3] + 10)), ("KEEP SHARP", green, sharp)):
        targets = pick(found, 4 if text != "KEEP SHARP" else 2)
        if targets:
            try:
                leader_note(ctx.part, view, [text], targets, at)
            except Exception as ex:
                ctx.problem("note " + text, ex)


def components(root):
    """Files of all parts used in an assembly, at any depth."""
    found, todo = [], list(root.GetChildren())
    while todo:
        c = todo.pop()
        todo += c.GetChildren()
        owner = c.Prototype.OwningPart if c.Prototype else None
        if owner and owner.FullPath not in found:
            found.append(owner.FullPath)
    return sorted(found)


def convert(src, cls):
    name = os.path.splitext(os.path.basename(src))[0]
    dst = os.path.join(os.path.dirname(src), name + "_dwg.prt")
    if os.path.exists(dst):
        return "SKIPPED  drawing already exists: " + os.path.basename(dst)
    model, status = S.Parts.OpenBaseDisplay(src)
    if model is None:
        why = "; ".join(status.GetStatusDescription(i) for i in range(status.NumberUnloadedParts))
        raise RuntimeError("NX could not open the file: " + (why or "no reason given"))
    bodies = [b for b in model.Bodies]
    root = model.ComponentAssembly.RootComponent
    if root and not bodies:
        return components(root)
    if not bodies:
        return "SKIPPED  no 3D body in " + os.path.basename(src)
    model_set = next((r for r in model.GetAllReferenceSets() if r.Name == "MODEL"), None)
    refset = "MODEL" if model_set else "Entire Part"
    if model_set:                       # draw what the assembly shows, not construction bodies
        tags = {o.Tag for o in model_set.AskMembersInReferenceSet()}
        shown = [b for b in bodies if b.Tag in tags]
        refset, bodies = ("MODEL", shown) if shown else ("Entire Part", bodies)
    lo, hi = body_box(bodies)
    NORMALS.clear()
    rows = PLACED[0] = orientation(bodies, lo, hi)
    unit = 25.4 if model.PartUnits == NXOpen.BasePart.Units.Inches else 1.0      # the drawing is in mm
    lo, hi = [v * unit for v in lo], [v * unit for v in hi]
    mid = [(lo[i] + hi[i]) / 2 for i in range(3)]
    size = [abs(v) for v in turned(rows, [hi[i] - lo[i] for i in range(3)])]
    holes = openings(bodies, rows, mid, unit)
    wire_cut = steel_pockets(bodies, rows, mid, unit) if holes else []
    if wire_cut:
        holes = [h for h in holes if h[0]] + wire_cut
    plan = choose_layout(*size, holes)
    num, den = plan["scale"]

    shutil.copyfile(TEMPLATE, dst)
    try:
        part, _ = S.Parts.OpenBaseDisplay(dst)
        turn = NXOpen.Matrix3x3()                       # the part's own axes as seen in the drawing
        turn.Xx, turn.Xy, turn.Xz = [float(r[0]) for r in rows]
        turn.Yx, turn.Yy, turn.Yz = [float(r[1]) for r in rows]
        turn.Zx, turn.Zy, turn.Zz = [float(r[2]) for r in rows]
        # Put the part's centre on the drawing's origin: NX places views by the origin, and a part
        # modelled far away from it would otherwise land off the sheet.
        spot = [-v for v in turned(rows, mid)]
        part.ComponentAssembly.AddComponent(model, refset, name, NXOpen.Point3d(*spot), turn, -1)
        lo, hi = [-v / 2 for v in size], [v / 2 for v in size]
        sheet = list(part.DrawingSheets)[0]
        sheet.Open()
        sheet.SetParameters(sheet.Height, sheet.Length, float(num), float(den), sheet.Units, sheet.ProjectionAngle)
        fill_title_block(part, title_fields(name))
        ctx = Sheet(part, cls, num / den, lo, hi, (1, 1, 0) if plan["block"] else (0, 0, 0))
        ctx.wire_cut = bool(wire_cut)
        # Create the projections on one cross first: NX takes the projection direction from the
        # placement points, so moving a view before projecting from it would tilt the next one.
        x, y = plan["top"]
        views = {"top": base_view(part, "Top", num, den, NXOpen.Point3d(float(x), float(y), 0.0))}
        views["side"] = projected_view(part, views["top"], num, den, NXOpen.Point3d(x + 300.0, float(y), 0.0))
        if "below" in plan:
            views["below"] = projected_view(part, views["side"], num, den, NXOpen.Point3d(x + 300.0, y - 200.0, 0.0))
        for key, v in views.items():
            if abs(UF.Draw.AskViewScale(v.Tag)[1] - num / den) > 1e-6:
                raise RuntimeError("view %s has the wrong scale" % v.Name)
            centre_view(v, lo, hi, plan[key])
        dash_hidden_lines(part, views["top"])
        first, second, vertical = cut_lines(holes)
        for key, cut in (("first", first), ("second", second), ("vertical", vertical)):
            if key in plan and cut is not None:
                try:
                    at = (cut, 0) if key == "vertical" else (0, cut)
                    views[key] = section_view(part, sheet, views["top"], num, den, key == "vertical", at, plan[key])
                    centre_view(views[key], lo, hi, plan[key])
                    half = (size[1] if key == "vertical" else size[2]) * num / den / 2
                    letter_section(part, views[key], "ABC"[sum(k in views for k in ("first", "second", "vertical")) - 1],
                                   (plan[key][0], plan[key][1] - half - 7))
                except Exception as ex:
                    ctx.problem("section view", ex)
        isos = []
        known = {v.Name for v in part.ModelingViews}
        for model_view, area in zip(("Isometric", "ISO2"), plan["iso"]):
            if model_view in known:             # ISO2 comes with the template
                n2, d2 = iso_scale(*size, area, num / den)
                spot = ((area[0] + area[2]) / 2, (area[1] + area[3]) / 2)
                v = base_view(part, model_view, n2, d2, NXOpen.Point3d(float(spot[0]), float(spot[1]), 0.0))
                centre_view(v, lo, hi, spot)
                isos.append((v, spot, n2 / d2))
        update = lambda: part.DraftingViews.UpdateViews(NXOpen.Drawings.DraftingViewCollection.ViewUpdateOption.All, sheet)
        update()
        for key in ("top", "side", "below", "first", "second", "vertical"):
            if key in views:
                check_square(views[key])
                cut = key in ("first", "second", "vertical")
                dimension_view(ctx, views[key], "section" if cut else "top" if key == "top" else "side")
        if any(not h[0] for h in holes):
            area = (12, 32, 382, 118) if plan["block"] else (12, 40, 330, 200)
            pocket_details(ctx, views["top"], holes, area)
        if wire_cut:
            wire_cut_note(ctx, views["top"], wire_cut)
        w, h, d = size
        for v, spot, k in isos[:1]:
            half = ((w + h) * 0.355 * k, (d * 0.41 + (w + h) * 0.205) * k)
            area_notes(ctx, v, (spot[0] - half[0], spot[1] - half[1], spot[0] + half[0], spot[1] + half[1]), plan["block"])
        part.Save(NXOpen.BasePart.SaveComponents.FalseValue, NXOpen.BasePart.CloseAfterSave.FalseValue)
    except Exception:
        S.Parts.CloseAll(NXOpen.BasePart.CloseModified.CloseModified, None)
        os.remove(dst)      # only ever the file created above
        raise
    for e in ctx.errors:
        say("    " + e)
    note = "%d views, %d dimensions, %d with %s tolerance" % (len(views) + len(isos), ctx.made, ctx.toleranced, cls)
    if ctx.skipped:
        note += ", %d smaller features not dimensioned" % ctx.skipped
    if ctx.failed:
        note += ", %d ITEMS FAILED" % ctx.failed
    # a round part's overall size is already on the sheet as a diameter
    missing = ["%s %.3f" % ("XYZ"[i], size[i]) for i in range(3)
               if i not in ctx.overall and not any(abs(size[i] - 2 * r) < 0.01 for r, _ in ctx.holes)]
    if missing:
        note += "; overall size to add by hand: " + ", ".join(missing)
    return "%-8s %s  scale %d:%d, %s" % ("CHECK" if ctx.failed or missing or not ctx.made else "OK", os.path.basename(dst), num, den, note)


def main(args):
    S.Parts.LoadOptions.ComponentLoadMethod = NXOpen.LoadOptions.LoadMethod.FromDirectory
    S.Parts.LoadOptions.ComponentsToLoad = NXOpen.LoadOptions.LoadComponents.All
    cls = tool_class()
    say("Tolerances: colour code for %s tools (settings.txt)" % cls)
    files = collect(args)
    bad = 0
    for i, f in enumerate(files, 1):
        t = time.time()
        try:
            result = convert(f, cls)
            if isinstance(result, list):
                known = {os.path.normcase(x) for x in files}
                new = [x for x in result if os.path.normcase(x) not in known and not x.lower().endswith("_dwg.prt")]
                files += new
                result = "ASSEMBLY %s: %d more part file(s) queued" % (os.path.basename(f), len(new))
        except Exception as ex:
            bad += 1
            where = traceback.extract_tb(ex.__traceback__)[-1].lineno
            result = "FAILED   %s: %s (convert.py line %d)" % (os.path.basename(f), ex, where)
        S.Parts.CloseAll(NXOpen.BasePart.CloseModified.CloseModified, None)
        say("[%d/%d] %s  %.0fs" % (i, len(files), result, time.time() - t))
    say("Done: %d file(s), %d failed." % (len(files), bad))


main(sys.argv[1:])
