"""Hole recognition on parts built in code, so no STEP fixture files are needed."""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet, BRepFilletAPI_MakeChamfer
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeWedge
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from cad import faces_of
from features import aag, arcs, bevels, holes


def box():
    return BRepPrimAPI_MakeBox(40, 30, 20).Shape()


def cyl(x, y, z, r, h, d=(0, 0, 1)):
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, z), gp_Dir(*d)), r, h).Shape()


def cut(a, *tools):
    for t in tools:
        a = BRepAlgoAPI_Cut(a, t).Shape()
    return a


def comp(shape):
    return {"name": "test part", "solid": shape, "faces": [(f, None) for f in faces_of(shape)]}


class AagTests(unittest.TestCase):
    def test_box_faces_have_four_convex_neighbours(self):
        s = box(); g = aag(s, faces_of(s))
        self.assertEqual(len(g), 6)
        for nb in g.values():
            self.assertEqual(len(nb), 4)
            self.assertEqual(set(nb.values()), {"convex"})

    def test_blind_hole_floor_is_concave(self):
        s = cut(box(), cyl(10, 15, 8, 3, 20)); g = aag(s, faces_of(s))
        self.assertIn("concave", {k for nb in g.values() for k in nb.values()})


class HoleTests(unittest.TestCase):
    def one(self, shape):
        hs = holes(comp(shape))
        self.assertEqual(len(hs), 1, [h["kind"] for h in hs])
        return hs[0]

    def test_through_hole(self):
        h = self.one(cut(box(), cyl(20, 15, -1, 5, 22)))
        self.assertEqual(h["kind"], "thru")
        self.assertAlmostEqual(2 * h["r"], 10, 6)
        self.assertAlmostEqual(h["depth"], 20, 6)
        self.assertEqual(h["cbore"], [])

    def test_blind_hole_depth(self):
        h = self.one(cut(box(), cyl(10, 15, 8, 3, 20)))
        self.assertEqual(h["kind"], "blind")
        self.assertAlmostEqual(h["depth"], 12, 6)

    def test_counterbore_folds_into_its_hole(self):
        h = self.one(cut(box(), cyl(20, 15, -1, 3, 22), cyl(20, 15, 15, 5, 10)))
        self.assertEqual(h["kind"], "thru")
        self.assertAlmostEqual(2 * h["r"], 6, 6)
        self.assertAlmostEqual(h["cbore"][0][0], 10, 6)
        self.assertAlmostEqual(h["cbore"][0][1], 5, 6)

    def test_every_counterbore_is_kept(self):
        """Bored from both ends, and stepped (the depth of the inner step is from the surface)."""
        bores = lambda h: [(round(d, 6), round(dp, 6)) for d, dp, _ in h["cbore"]]
        self.assertEqual(bores(self.one(cut(box(), cyl(20, 15, -1, 3, 22), cyl(20, 15, 15, 5, 10), cyl(20, 15, -1, 4, 4)))), [(10, 5), (8, 3)])
        self.assertEqual(bores(self.one(cut(box(), cyl(20, 15, -1, 3, 22), cyl(20, 15, 15, 5, 10), cyl(20, 15, 12, 4, 10)))), [(10, 5), (8, 8)])

    def test_boss_is_not_a_hole(self):
        h = self.one(BRepAlgoAPI_Fuse(box(), cyl(20, 15, 20, 4, 6)).Shape())
        self.assertEqual(h["kind"], "boss")

    def test_tilted_hole_is_found(self):
        d = (1 / math.sqrt(2), 0, 1 / math.sqrt(2))
        h = self.one(cut(box(), cyl(5, 15, -10, 2, 60, d)))
        self.assertEqual(h["kind"], "thru")
        self.assertAlmostEqual(abs(h["dir"][0]), d[0], 6)

    def test_fillet_is_not_a_hole(self):
        b = box(); mk = BRepFilletAPI_MakeFillet(b)
        mk.Add(2.0, TopoDS.Edge_s(TopExp_Explorer(b, TopAbs_EDGE).Current()))
        self.assertEqual(holes(comp(mk.Shape())), [])

    def test_colour_codes_are_collected(self):
        c = comp(cut(box(), cyl(20, 15, -1, 5, 22)))
        c["faces"] = [(f, "orange") for f, _ in c["faces"]]
        self.assertEqual(holes(c)[0]["codes"], ["orange"])


def first_edge(s):
    return TopoDS.Edge_s(TopExp_Explorer(s, TopAbs_EDGE).Current())


class ArcBevelTests(unittest.TestCase):
    def chamfered(self):
        b = box(); mk = BRepFilletAPI_MakeChamfer(b); mk.Add(3.0, first_edge(b)); return mk.Shape()

    def test_fillet_is_an_arc(self):
        b = box(); mk = BRepFilletAPI_MakeFillet(b); mk.Add(2.0, first_edge(b))
        a = arcs(comp(mk.Shape()))
        self.assertEqual(len(a), 1)
        self.assertAlmostEqual(a[0]["r"], 2, 6)

    def test_chamfer(self):
        bs = bevels(comp(self.chamfered()))
        self.assertEqual(len(bs), 1)
        self.assertTrue(bs[0]["chamfer"])
        self.assertAlmostEqual(bs[0]["legs"][0], 3, 6)

    def test_angled_wall_is_not_a_chamfer(self):
        bs = bevels(comp(BRepPrimAPI_MakeWedge(40, 30, 20, 30).Shape()))   # x shrinks 40 -> 30 over y = 30
        self.assertEqual(len(bs), 1)
        self.assertFalse(bs[0]["chamfer"])
        self.assertAlmostEqual(bs[0]["angle"], math.degrees(math.atan(10 / 30)), 6)

    def test_callouts_on_sheet(self):
        from drawing import build
        b = self.chamfered(); mk = BRepFilletAPI_MakeFillet(b)
        e = [TopoDS.Edge_s(x) for x in _edges(b)]
        mk.Add(2.0, e[-1]); sh = build(comp(mk.Shape()), "PROTO")[0]
        texts = [it[3] for it in sh.items if it[0] == "T"]
        self.assertIn("CH 3.0×45°", texts)   # no functional colour: plain, general tolerance
        self.assertIn("R2.0", texts)


def _edges(s):
    ex, out = TopExp_Explorer(s, TopAbs_EDGE), []
    while ex.More(): out.append(ex.Current()); ex.Next()
    return out


def build_sheet(shape, mode="PROTO", **kw):
    from drawing import build
    return build(comp(shape), mode, **kw)[0]


class DrawingCalloutTests(unittest.TestCase):
    """The recognised hole type reaches the sheet as a second callout line."""
    def svg(self, shape):
        from drawing import build
        sheet, _ = build(comp(shape), "PROTO")
        return sheet.svg()

    def test_counterbore_callout(self):
        svg = self.svg(cut(box(), cyl(20, 15, -1, 3, 22), cyl(20, 15, 15, 5, 10)))
        self.assertIn(">Ø6.0<", svg)   # screw clearance under a counterbore: plain, general tolerance
        self.assertNotIn(">Ø6.000", svg)
        self.assertIn("THRU  CBORE Ø10.000 +0.02/0 DP 5.000", svg)   # PROTO, Ø10 row of HOLE_TOL
        self.assertNotIn(">Ø10.000", svg)   # the bore has no callout of its own
        svg = self.svg(cut(box(), cyl(20, 15, -1, 3, 22), cyl(20, 15, 15, 5, 10), cyl(20, 15, -1, 4, 4)))
        self.assertIn("CBORE Ø10.000 +0.02/0 DP 5.000  CBORE Ø8.000", svg)   # bored from both ends
        svg = self.svg(cut(box(), cyl(20, 15, -1, 3, 22), cyl(20, 15, 15, 5, 10), cyl(20, 15, -1, 5, 6)))
        self.assertIn("THRU  2×CBORE Ø10.000 +0.02/0 DP 5.000", svg)

    def test_hole_tolerance_is_plus_side(self):
        sh = build_sheet(cut(box(), cyl(20, 15, -1, 2, 22)), "CT")   # Ø4 in CT: +0.01 / 0
        ts = [it[3] for it in sh.items if it[0] == "T"]
        i = ts.index("Ø4.000")
        self.assertEqual(ts[i + 1:i + 3], ["+0.01", "0"])

    def test_tap_drills_get_thread_callouts(self):
        svg = self.svg(cut(box(), cyl(10, 15, -1, 3.4, 22), cyl(28, 15, 8, 2.5, 20), cyl(20, 6, -1, 3.3, 22)))
        self.assertIn(">Ø6.8<", svg); self.assertIn("THRU  M8-6H THRU", svg)   # tap drill: plain, the thread governs
        self.assertIn("DP 12.000  M6-6H", svg)   # blind Ø5.0
        self.assertIn(">Ø6.600", svg)   # Ø6.6 is no tap drill: toleranced, no thread
        from drawing import thread
        self.assertIsNone(thread({"cbore": [], "kind": "thru", "r": 3.3}))
        self.assertIsNone(thread({"cbore": [(11, 6.4, (0, 6.4))], "kind": "thru", "r": 2.5}))   # counterbored: a screw clearance

    def test_blind_hole_callout(self):
        self.assertIn("DP 12.000", self.svg(cut(box(), cyl(10, 15, 8, 3, 20))))


class OrdinateTests(unittest.TestCase):
    def test_spread_keeps_pitch_and_order(self):
        from drawing import spread
        ps = [0, 0.5, 1, 1.2, 10, 30, 30.1]
        qs = spread(ps, 3.4)
        self.assertEqual(len(qs), len(ps))
        self.assertTrue(all(b - a >= 3.4 - 1e-9 for a, b in zip(qs, qs[1:])))
        self.assertAlmostEqual(qs[4], 10)                      # an uncrowded label stays on its feature
        self.assertAlmostEqual(sum(qs[:4]) / 4, sum(ps[:4]) / 4)   # a crowded run stays centred on its features

    def texts(self, shape):
        from drawing import build
        sheet, _ = build(comp(shape), "PROTO")
        return [it[3].split(" ±")[0] for it in sheet.items if it[0] == "T"]   # drop the "±0.1" tail

    def test_every_step_level_and_hole_centre_is_dimensioned(self):
        step = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 20), 15, 30, 8).Shape()
        t = self.texts(cut(BRepAlgoAPI_Fuse(box(), step).Shape(), cyl(28, 12, -1, 2, 30)))
        for lab in ("0.000", "15.0", "40.0", "20.0", "28.0", "30.0"):   # plain: no functional colour
            self.assertIn(lab, t)
        self.assertIn("28.000 (CEN)", t)   # the hole centre on the length axis: critical, 3 decimals
        self.assertIn("12.000 (CEN)", t)

    def test_tiny_faces_are_not_dimensioned(self):
        nick = BRepPrimAPI_MakeBox(gp_Pnt(10, 10, 19.9), 0.5, 0.5, 0.2).Shape()   # 0.25 mm² floor, like engraving
        t = self.texts(cut(box(), nick))
        self.assertNotIn("19.9", t)
        self.assertIn("20.0", t)


class CriticalTests(unittest.TestCase):
    def test_functional_faces_get_tolerances_others_plain(self):
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from drawing import build
        top = lambda f: BRepAdaptor_Surface(f).Plane().Location().Z() > 19 and abs(BRepAdaptor_Surface(f).Plane().Axis().Direction().Z()) > .9
        c = comp(box()); c["faces"] = [(f, "orange" if top(f) else None) for f, _ in c["faces"]]   # part area: ±0.02 in PROTO
        texts = [it[3] for it in build(c, "PROTO")[0].items if it[0] == "T"]
        self.assertIn("20.000 ±0.02", texts)   # touches the part area: critical
        self.assertIn("40.0", texts)           # plain, governed by the general tolerance
        self.assertFalse(any(t.startswith("40.0 ±") for t in texts))


class WireCutTests(unittest.TestCase):
    def test_note_once_when_flagged(self):
        from drawing import WIRE_CUT_NOTE
        texts = lambda **kw: [it[3] for it in build_sheet(box(), **kw).items if it[0] == "T"]
        self.assertEqual(texts(wire_cut=True).count(WIRE_CUT_NOTE), 1)
        self.assertNotIn(WIRE_CUT_NOTE, texts())


class SectionTests(unittest.TestCase):
    def test_hatch_stays_inside_and_skips_holes(self):
        from drawing import hatch
        sq = lambda a, b: [((a, a), (b, a)), ((b, a), (b, b)), ((b, b), (a, b)), ((a, b), (a, a))]
        segs = hatch(sq(0, 10) + sq(3, 7), 1.0)   # 10 mm square with a 4 mm hole
        self.assertTrue(segs)
        for (x1, y1), (x2, y2) in segs:
            for t in (0.25, 0.5, 0.75):
                x, y = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
                self.assertTrue(-1e-6 <= x <= 10 + 1e-6 and -1e-6 <= y <= 10 + 1e-6)
                self.assertFalse(3 + 1e-6 < x < 7 - 1e-6 and 3 + 1e-6 < y < 7 - 1e-6, (x, y))

    def sheet(self, shape):
        from drawing import build
        return build(comp(shape), "PROTO")[0]

    def test_section_through_counterbores(self):
        sh = self.sheet(cut(box(), cyl(10, 15, -1, 3, 22), cyl(10, 15, 15, 5, 10), cyl(30, 15, -1, 3, 22), cyl(30, 15, 15, 5, 10)))
        texts = [it[3] for it in sh.items if it[0] == "T"]
        layers = {it[2] for it in sh.items if it[0] == "P"}
        self.assertIn("SECTION A-A", texts)
        self.assertIn("CHAIN", layers)       # cutting-plane line on the TOP view
        self.assertIn("HATCH", layers)
        self.assertEqual(texts.count("2×Ø6.0"), 2)   # callout in TOP and in the section
        self.assertIn("15.000 (INT) (2x)", texts)   # both counterbore floors: one internal level in the section

    def test_no_section_without_holes(self):
        texts = [it[3] for it in self.sheet(box()).items if it[0] == "T"]
        self.assertNotIn("SECTION A-A", texts)

    def test_section_through_sideways_hole(self):
        """A hole along X crosses the section: its centre height goes on the section's left edge."""
        texts = [it[3] for it in self.sheet(cut(box(), cyl(-1, 15, 10, 3, 42, (1, 0, 0)))).items if it[0] == "T"]
        self.assertIn("SECTION A-A", texts)
        self.assertEqual(sum(t.startswith("10.000 (CEN)") for t in texts), 2)   # the FRONT view and the section


class MultiSectionTests(unittest.TestCase):
    def test_second_section_covers_the_missed_hole(self):
        from drawing import basis, extents, sections
        from cad import bbox
        shape = cut(box(), cyl(10, 10, -1, 2, 22), cyl(30, 10, -1, 2, 22), cyl(20, 22, -1, 2, 22))
        c = comp(shape); bb = bbox(shape); B = basis("auto", bb); lo, hi = extents(bb, B)
        secs = sections(c, B, lo, hi, bb)
        self.assertGreaterEqual(len(secs), 2)
        self.assertEqual((secs[0]["k"], secs[0]["d"], len(secs[0]["holes"])), (1, 10.0, 2))   # the row of two first
        covered = {round(h["pos"][0] + h["pos"][1], 3) for sc in secs for h in sc["holes"]}
        self.assertEqual(len(covered), 3)                                                     # every hole in some section
        self.assertEqual(len({(sc["k"], sc["d"]) for sc in secs}), len(secs))                 # all planes differ
        texts = [it[3] for it in build_sheet(shape).items if it[0] == "T"]
        self.assertIn("SECTION A-A", texts); self.assertIn("SECTION B-B", texts)


class DetailTests(unittest.TestCase):
    def test_scale_ladder(self):
        from drawing import detail_scale
        self.assertEqual(detail_scale(3.2, 2), 10)    # 32 mm fits the 60 mm box at 10:1
        self.assertEqual(detail_scale(10, 2), 5)      # 100 mm would not: 5:1
        self.assertEqual(detail_scale(14, 2), 4)
        self.assertIsNone(detail_scale(3.2, 10))      # not larger than the main view: no detail

    def test_small_fillet_gets_a_detail(self):
        from drawing import basis, extents, detail_targets, detail_windows
        from cad import bbox
        b = BRepPrimAPI_MakeBox(200, 30, 20).Shape(); mk = BRepFilletAPI_MakeFillet(b); mk.Add(0.5, first_edge(b))
        shape = mk.Shape(); c = comp(shape); bb = bbox(shape); B = basis("auto", bb); lo, hi = extents(bb, B)
        ts = detail_targets(c, B, lo, hi)
        self.assertTrue(any(t[2] and t[2][0] == "R" for t in ts))   # R0.5 is under 2% of 200 mm
        self.assertLessEqual(len(detail_windows(ts * 10, 16)), 5)  # merged and capped
        texts = [it[3] for it in build_sheet(shape).items if it[0] == "T"]
        self.assertTrue(any(t.startswith("DETAIL D (") for t in texts), [t for t in texts if "DETAIL" in t])


class WitnessTests(unittest.TestCase):
    """Every ordinate witness line and leader starts on its feature; labels moved by spread jog to it."""
    @classmethod
    def setUpClass(cls):
        hs = [(8, 8, 2), (30, 10, .4), (31, 20, .4), (32, 30, .4), (60, 40, 3), (60, 10, 3), (45, 25, 1.5), (70, 25, 1.5)]
        cls.sh = build_sheet(cut(BRepPrimAPI_MakeBox(80, 50, 20).Shape(), *[cyl(x, y, -1, r, 22) for x, y, r in hs]))
        cls.geo = [it[1] for it in cls.sh.items if it[0] == "P" and it[2] in ("VISIBLE", "HIDDEN")]
        cls.circles = []   # (centre, radius) of every drawn arc: the circumcentre of three vertices, all vertices equidistant
        for pl in cls.geo:
            if len(pl) < 5: continue
            (ax, ay), (bx, by), (cx, cy) = pl[0], pl[len(pl) // 2], pl[-2]
            d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
            if abs(d) < 1e-9: continue
            ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
            uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
            ds = [math.hypot(x - ux, y - uy) for x, y in pl]
            if max(ds) - min(ds) < 1e-6: cls.circles.append(((ux, uy), ds[0]))

    def on_geometry(self, q):
        """Distance from q to the nearest drawn edge segment, drawn circle, or circle centre."""
        def seg(a, b):
            dx, dy = b[0] - a[0], b[1] - a[1]; t = max(0, min(1, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / (dx * dx + dy * dy or 1)))
            return math.hypot(q[0] - a[0] - t * dx, q[1] - a[1] - t * dy)
        ds = [math.hypot(q[0] - c[0], q[1] - c[1]) for c, _ in self.circles]
        return min([seg(a, b) for pl in self.geo for a, b in zip(pl, pl[1:])] + ds + [abs(d - r) for d, (_, r) in zip(ds, self.circles)])

    def test_starts_on_the_feature(self):
        links = [l for l in self.sh.links if l["kind"] != "detail"]
        self.assertGreaterEqual(len(self.circles), 8)   # every hole circle in TOP was found
        self.assertGreater(sum(l["kind"] == "leader" for l in links), 8)   # 2×, 3× callouts fan out to every hole
        tips = {(round(it[1][1][0], 9), round(it[1][1][1], 9)) for it in self.sh.items if it[0] == "P" and len(it[1]) == 3}   # arrowheads
        dots = [(sum(x for x, _ in it[1][:8]) / 8, sum(y for _, y in it[1][:8]) / 8) for it in self.sh.items if it[0] == "P" and len(it[1]) == 9]
        for l in links:
            at = l["at"]
            if l["label"] == "0.000": continue   # the datum crosshair, checked below
            self.assertLess(self.on_geometry(at), 1e-6, l["label"])
            if l["kind"] == "leader": self.assertIn((round(at[0], 9), round(at[1], 9)), tips)
            else:
                self.assertTrue(any(math.hypot(at[0] - x, at[1] - y) < 1e-6 for x, y in dots), l["label"])
                self.assertAlmostEqual(math.hypot(l["path"][0][0] - at[0], l["path"][0][1] - at[1]), 1, 9)   # 1 mm off the feature
        cross = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for it in self.sh.items if it[0] == "P" and it[2] == "DIM" and len(it[1]) == 2
                 for a, b in [it[1]] if math.hypot(b[0] - a[0], b[1] - a[1]) == 8]
        for l in links:
            if l["label"] == "0.000" and l["kind"] == "ordinate":
                self.assertTrue(any(math.hypot(l["at"][0] - x, l["at"][1] - y) < 1e-6 for x, y in cross) or self.on_geometry(l["at"]) < 1e-6)

    def test_spread_keeps_pitch_under_a_cap(self):
        from drawing import spread
        self.assertEqual(spread([0, 1, 2], 4), [-3.0, 1.0, 5.0])     # a crowded run centres on its features
        self.assertEqual(spread([0, 1, 2], 4, hi=3), [-5.0, -1.0, 3.0])   # capped: slides down, pitch kept

    def test_spread_label_jogs_but_start_stays(self):
        moved = [l for l in self.sh.links if l["kind"] == "ordinate" and len(l["path"]) == 4]
        self.assertTrue(moved)
        for l in moved:
            k = 0 if l["path"][0][0] == l["at"][0] else 1   # the axis the ordinate measures along
            self.assertEqual(l["path"][0][k], l["at"][k])
            self.assertGreater(abs(l["end"][k] - l["at"][k]), 1e-3)
        self.assertTrue(any(l["label"].startswith("31.000 (CEN)") for l in self.sh.links))

    def test_no_line_crosses_text(self):
        from drawing import text_box, _clip
        boxes = [(text_box(it), it[3]) for it in self.sh.items if it[0] == "T"]
        bad = [(l["label"], t) for l in self.sh.links for b, t in boxes if _clip([l["path"]], *b)]
        self.assertEqual(bad, [])

    def test_dense_plate_has_no_crossings(self):
        """Step, counterbores, blind holes and a pin cluster: sections, details and letters dodge every line."""
        from drawing import text_box, _clip
        step = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 20), 30, 80, 8).Shape()
        tools = [cyl(x, y, -1, 3, 40) for x in (45, 70, 95) for y in (15, 65)] + [cyl(x, 40, 8, 2, 20) for x in (50, 90)]
        tools += [t for y in (12, 68) for t in (cyl(10, y, -1, 2.75, 40), cyl(10, y, 22, 4.5, 10))]
        tools += [cyl(70 + 1.2 * i, 36 + 4 * i, -1, .5, 40) for i in range(4)] + [cyl(110, 40, -1, 5, 40), cyl(20, 40, -1, 1.5, 40)]
        sh = build_sheet(cut(BRepAlgoAPI_Fuse(BRepPrimAPI_MakeBox(120, 80, 20).Shape(), step).Shape(), *tools))
        self.assertTrue(any(l["kind"] == "detail" for l in sh.links))
        boxes = [(text_box(it), it[3]) for it in sh.items if it[0] == "T"]
        self.assertEqual([(l["label"], t) for l in sh.links for b, t in boxes if _clip([l["path"]], *b)], [])

    def test_jogs_are_steep_and_rows_get_one_leader(self):
        from drawing import Sheet
        sh = Sheet(); sh.ordinates([(x * .5, -20, f"{x}", ("none", 0)) for x in range(10)], "top", 0)   # crowded: labels move up to 16 mm
        self.assertTrue(any(len(l["path"]) == 4 and abs(l["end"][0] - l["at"][0]) > 10 for l in sh.links))
        for l in sh.links:
            if len(l["path"]) == 4:
                (ax, ay), (bx, by) = l["path"][1:3]; k = 0 if l["path"][0][0] == l["at"][0] else 1
                along, across = abs((bx, by)[k] - (ax, ay)[k]), abs((bx, by)[1 - k] - (ax, ay)[1 - k])
                if across < 12 - 1e-6: self.assertLessEqual(along, across / .58 + 1e-6, l["label"])   # steeper than 60° off the edge unless capped
        heads = [l["end"] for l in self.sh.links if l["kind"] == "leader" and "×" in l["label"]]   # one row = one text end
        self.assertTrue(heads); self.assertEqual(len(heads), len(set(heads)))   # an n× row has one leader

    def test_leader_dodges_lines(self):
        from drawing import Sheet, _crosses
        sh = Sheet(); sh.links.append(dict(path=[(20, 5), (20, 15)]))   # a witness line across the straight route
        sh.leader((0, 0), (40, 20), "X"); p = sh.links[-1]["path"]
        self.assertFalse(any(_crosses(a, b, (20, 5), (20, 15)) for a, b in zip(p, p[1:])))

    def test_dxf_witness_layer(self):
        import tempfile, ezdxf
        with tempfile.TemporaryDirectory() as d:
            self.sh.dxf(d + "/s.dxf"); doc = ezdxf.readfile(d + "/s.dxf")
        self.assertEqual(doc.layers.get("DIM_WITNESS").dxf.lineweight, 13)
        self.assertTrue(len(doc.modelspace().query('LWPOLYLINE[layer=="DIM_WITNESS"]')))

    def test_leader_jogs_around_text(self):
        from drawing import Sheet, _clip, text_box
        sh = Sheet(); sh.text(10, 10, "BLOCK", 3.5)   # sits right on the straight line from (0, 0) to (40, 20)
        sh.leader((0, 0), (40, 20), "X")
        l = sh.links[0]
        self.assertEqual(l["path"][0], (0, 0)); self.assertEqual(len(l["path"]), 3)
        self.assertFalse(_clip([l["path"]], *text_box(sh.items[0])))


def pocket_plate():
    """Box with two through pockets (wire-cut work) and one blind pocket."""
    a = BRepPrimAPI_MakeBox(gp_Pnt(10, 8, -1), 15, 8, 22).Shape(); b = BRepPrimAPI_MakeBox(gp_Pnt(30, 20, -1), 6, 6, 22).Shape()
    return cut(BRepPrimAPI_MakeBox(40, 30, 20).Shape(), a, b, BRepPrimAPI_MakeBox(gp_Pnt(30, 4, 12), 5, 5, 9).Shape())


class PocketTests(unittest.TestCase):
    def test_through_pockets_only(self):
        from features import pockets
        ps = pockets(comp(pocket_plate()), (0, 0, 1))
        self.assertEqual(len(ps), 2)                       # the blind pocket is not wire cut
        self.assertTrue(all(p[0] < 36.01 and p[1] >= 8 for p in ps))

    def test_wire_cut_note_fans_out(self):
        from drawing import WIRE_CUT, WIRE_CUT_NOTE
        sh = build_sheet(pocket_plate(), wire_cut=True); texts = [it[3] for it in sh.items if it[0] == "T"]
        self.assertIn(WIRE_CUT[0], texts); self.assertIn(WIRE_CUT[1], texts)
        self.assertNotIn(WIRE_CUT_NOTE, texts)             # not repeated in the notes
        self.assertEqual(sum(l["label"] == WIRE_CUT[0] for l in sh.links), 2)   # one leader per pocket, no "2×"

    def test_steel_removal_sign_follows_the_face(self):
        """Fitting-area (0.005 max steel removal) pocket walls: the wall looking back to the datum grows."""
        c = comp(cut(BRepPrimAPI_MakeBox(40, 30, 20).Shape(), BRepPrimAPI_MakeBox(gp_Pnt(10, 8, -1), 15, 8, 22).Shape()))
        from features import plane_faces
        c["faces"] = [(f, "medium_steel" if x and x[3] else None) for (f, _), x in zip(c["faces"], plane_faces(c))]
        from drawing import build
        ts = [it[3] for it in build(c, "PROTO")[0].items if it[0] == "T"]
        lab = lambda v: next(i for i, t in enumerate(ts) if t.startswith(v + " (INT)"))
        self.assertEqual(ts[lab("25.000") + 1:lab("25.000") + 3], ["+0.005", "0"])   # normal -x: removal moves it to +x
        self.assertEqual(ts[lab("10.000") + 1:lab("10.000") + 3], ["0", "-0.005"])  # normal +x: removal moves it to -x


class LeftOutTests(unittest.TestCase):
    def test_note_when_no_room(self):
        from unittest import mock
        with mock.patch("drawing._fit", return_value=None):
            texts = [it[3] for it in build_sheet(cut(box(), cyl(10, 15, -1, 3, 22), cyl(30, 15, -1, 3, 22))).items if it[0] == "T"]
        self.assertIn("1 SECTION NOT SHOWN: NO ROOM ON THIS SHEET", texts)
        self.assertNotIn("SECTION A-A", texts)


class DatumTests(unittest.TestCase):
    def texts(self, shape, datum):
        from drawing import build
        return [it[3] for it in build(comp(shape), "PROTO", datum=datum)[0].items if it[0] == "T"]

    def moved(self, x):
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
        from OCP.gp import gp_Trsf, gp_Vec
        t = gp_Trsf(); t.SetTranslation(gp_Vec(x, 0, 0)); return BRepBuilderAPI_Transform(box(), t).Shape()

    def test_model_origin_inside_the_part(self):
        ts = self.texts(self.moved(-10), "model")   # x runs -10 .. 30: the low face measures -10 from the origin
        self.assertIn("DATUM 0.000 = MODEL ORIGIN", ts)
        self.assertIn("-10.0", ts)
        self.assertGreaterEqual(ts.count("0.000"), 4)   # crosshair label in front, top, right and iso

    def test_corner_when_asked_or_origin_off_the_part(self):
        self.assertIn("DATUM 0.000 = BOUNDING BOX CORNER", self.texts(self.moved(-10), "corner"))
        self.assertIn("DATUM 0.000 = BOUNDING BOX CORNER (MODEL ORIGIN IS OFF THE PART)", self.texts(self.moved(50), "model"))

    def test_corner_measures_positive_from_top_right_and_bottom(self):
        """Like the reference 3050 sheet: 0 at the high end of R and D and the low end of U, no negative values."""
        ts = self.texts(self.moved(-10), "corner")   # x runs -10 .. 30: the far face is 40 from the high end
        self.assertIn("40.0", ts)
        self.assertFalse([t for t in ts if t.startswith("-") and t[1:2].isdigit() and t not in ("-0.005", "-0.01", "-0.02")])

    def test_datum_per_axis(self):
        """x runs -10 .. 30 on the moved box (40 x 30 x 20)."""
        ts = self.texts(self.moved(-10), {"x": "min", "y": "min", "z": "min"})
        self.assertIn("DATUM 0.000 = X LEFT EDGE, Y FRONT EDGE, Z BOTTOM FACE", ts)
        self.assertIn("40.0", ts)
        ts = self.texts(self.moved(-10), {"x": "centre", "y": "max", "z": "max"})
        self.assertIn("-20.0", ts); self.assertIn("20.0", ts)             # centre: signed both ways
        self.assertIn("DATUM 0.000 = X CENTRE, Y BACK EDGE, Z TOP FACE", ts)
        ts = self.texts(self.moved(-10), {"x": 5, "y": "origin", "z": "min"})
        self.assertIn("-5.0", ts); self.assertIn("35.0", ts)              # 5 mm in from the left edge
        self.assertIn("DATUM 0.000 = X 5 FROM LEFT EDGE, Y MODEL ORIGIN, Z BOTTOM FACE", ts)

    def test_datum_offset_off_the_part(self):
        from drawing import DatumError
        with self.assertRaises(DatumError): self.texts(box(), {"x": 50, "y": "min", "z": "min"})

    def test_pick_snaps_to_hole_centre_and_face(self):
        from drawing import datum_pick, DatumError
        c = comp(cut(box(), cyl(10, 15, -1, 3, 22)))   # 40 x 30 x 20, Ø6 through hole at (10, 15)
        self.assertEqual(datum_pick(c, (13.0, 15.0, 8.0)), dict(x=10.0, y=15.0, z=None, label="Ø6.000 CENTRE (X, Y)"))
        self.assertEqual(datum_pick(c, (30.0, 5.0, 20.1)), dict(x=None, y=None, z=20.0, label="FACE (Z)"))   # 0.1 off the top face
        self.assertEqual(datum_pick(c, (40.0, 20.0, 5.0))["x"], 40.0)
        with self.assertRaises(DatumError): datum_pick(c, (20.0, 15.0, 10.0))   # inside the solid, on no face
        big = comp(cut(BRepPrimAPI_MakeBox(200, 150, 20).Shape(), cyl(100, 75, -1, 10, 22)))   # 251 mm diagonal: mesh off by up to 1 mm
        self.assertEqual(datum_pick(big, (110.9, 75.0, 10.0))["x"], 100.0)   # 0.9 mm off the Ø20 wall

    def test_corner_steel_removal_sign(self):
        """Measured from the high end, the wall whose normal points at the datum (+x) is the one that grows."""
        c = comp(cut(BRepPrimAPI_MakeBox(40, 30, 20).Shape(), BRepPrimAPI_MakeBox(gp_Pnt(10, 8, -1), 15, 8, 22).Shape()))
        from features import plane_faces
        from drawing import build
        c["faces"] = [(f, "medium_steel" if x and x[3] else None) for (f, _), x in zip(c["faces"], plane_faces(c))]
        ts = [it[3] for it in build(c, "PROTO", datum="corner")[0].items if it[0] == "T"]
        lab = lambda v: next(i for i, t in enumerate(ts) if t.startswith(v + " (INT)"))
        self.assertEqual(ts[lab("30.000") + 1:lab("30.000") + 3], ["+0.005", "0"])   # wall at x=10, normal +x
        self.assertEqual(ts[lab("15.000") + 1:lab("15.000") + 3], ["0", "-0.005"])   # wall at x=25, normal -x


class SheetToExcelTests(unittest.TestCase):
    """A built sheet exported as SVG, DXF and PDF reads back the same tagged texts, and the Ø8 hole callout
    becomes one Dimensions row with its value, tolerance and note; the workbook opens as a zip of those sheets."""
    def test_all_three_exports_read_back_the_same_values(self):
        import io, tempfile, zipfile
        import sheetdata, xlsx
        sh = build_sheet(cut(box(), cyl(12, 15, -1, 4, 22)))
        with tempfile.TemporaryDirectory() as d:
            sh.dxf(f"{d}/s.dxf"); sh.pdf(f"{d}/s.pdf")
            got = {e: sheetdata.read(f"s.{e}", Path(f"{d}/s.{e}").read_bytes()) for e in ("dxf", "pdf")}
        got["svg"] = sheetdata.read("s.svg", sh.svg().encode())
        key = lambda L: sorted((r["t"].strip(), r.get("k"), r.get("f"), r.get("p"), r.get("g")) for r in L)
        self.assertEqual(key(got["svg"]), key(got["pdf"])); self.assertEqual(key(got["dxf"]), key(got["pdf"]))
        tables = {n: rows for n, _, rows in sheetdata.tables(got["svg"])}
        hole = [r for r in tables["Dimensions"] if r[0] == "Callout" and r[1] == "TOP"]
        self.assertEqual([r[3:8] + r[9:10] for r in hole], [["Hole Ø", 1, 8.0, 0.01, 0.0, "THRU"]])
        self.assertIn(["Material", "1.2344"], tables["Title block"])
        z = zipfile.ZipFile(io.BytesIO(xlsx.workbook(sheetdata.tables(got["pdf"]))))
        self.assertIn('name="Dimensions"', z.read("xl/workbook.xml").decode())
        self.assertIn("Ø8.000", z.read("xl/worksheets/sheet2.xml").decode())   # sheet1 is Read from

    def test_pdf_without_its_data_is_read_from_the_page(self):
        """An older export (no packed data): the page text gives every text, the title block by place and the
        hole's tolerance stack by distance."""
        import re, tempfile
        import sheetdata
        sh = build_sheet(cut(box(), cyl(12, 15, -1, 4, 22)))
        with tempfile.TemporaryDirectory() as d: sh.pdf(f"{d}/s.pdf"); data = Path(f"{d}/s.pdf").read_bytes()
        recs = sheetdata.read("s.pdf", re.sub(rb"drawing-studio-data:[A-Za-z0-9+/=]+", b"", data))
        self.assertEqual(sheetdata.source(recs), "layout")
        self.assertEqual(sorted(r["t"] for r in recs), sorted(r["t"].strip() for r in sh.records()))
        t = {n: rows for n, _, rows in sheetdata.tables(recs, "pdf")}
        self.assertIn(["Material", "1.2344"], t["Title block"])
        self.assertIn(["Hole Ø", 1, 8.0, 0.01, 0.0], [r[3:8] for r in t["Dimensions"]])
        self.assertEqual(len(t["Notes"]), 4)


if __name__ == "__main__":
    unittest.main()


class CustomDimTests(unittest.TestCase):
    def test_custom_dim_is_true_length_and_flagged(self):
        from drawing import CUSTOM_NOTE
        sh = build_sheet(box(), custom_dims=[{"a": [0, 0, 0], "b": [40, 30, 20]}])   # the body diagonal
        texts = [it[3] for it in sh.items if it[0] == "T"]
        self.assertIn(f"{math.dist((0, 0, 0), (40, 30, 20)):.3f}".rstrip("0"), texts)
        self.assertIn("C1", texts); self.assertIn(CUSTOM_NOTE, texts)
        self.assertEqual([l["label"] for l in sh.links if l["kind"] == "custom"], ["C1"])


class GdtTests(unittest.TestCase):
    """Feature control frames and datum feature symbols placed by hand, as in SolidWorks."""
    def texts(self, sh, n0=0):
        return [it[3] for it in sh.items[n0:] if it[0] == "T"]

    def test_frame_has_its_cells_one_label_and_a_leader(self):
        from drawing import Sheet, gdt_frame, GDT_H
        sh = Sheet()
        x0, y0, x1, y1 = gdt_frame(sh, (100, 100), [{"symbol": "position", "tol1": "\u00d80.02(M)", "datums": ["A", "B", "C(M)"]}], to=(90, 80))
        self.assertEqual(self.texts(sh), ["\u00d80.02", "M", "A", "B", "C", "M"])
        self.assertEqual((x0, y0, y1 - y0), (100, 100, GDT_H)); self.assertGreater(x1 - x0, 4 * GDT_H)
        self.assertEqual(len({sh.groups[n] for n, it in enumerate(sh.items) if it[0] == "T"}), 1)   # dragged as one
        self.assertTrue(all(sh.tag(n)["k"] == "gdt" for n, it in enumerate(sh.items) if it[0] == "T"))
        lead = [l for l in sh.links if l["kind"] == "leader"]
        self.assertEqual(lead[0]["at"], (90, 80)); self.assertEqual(lead[0]["end"], (100, 103))   # arrow on the feature, from the near end

    def test_two_frames_tolerance_2_modifiers_composite_and_a_note(self):
        from drawing import Sheet, gdt_frame, GDT_H
        rows = [{"symbol": "position", "tol1": "\u00d8.005(M)", "tol2": "0.01(ST)", "datums": ["C", "A-B"]},
                {"symbol": "flatness", "tol1": "S\u00d8.001(T)(F)(P)(U)(S)(L)", "datums": ["C"]}]
        sh = Sheet(); x0, y0, x1, y1 = gdt_frame(sh, (100, 100), rows, composite=True, below="2X", to=(300, 80))
        self.assertEqual(self.texts(sh), ["\u00d8.005", "M", "0.01", "ST", "C", "A-B", "S\u00d8.001", "T", "F", "P", "U", "S", "L", "C", "2X"])
        self.assertEqual(y1 - 100, 2 * GDT_H); self.assertLess(y0, 100)   # two rows high, the note under them
        self.assertEqual([sh.tag(n).get("r") for n, it in enumerate(sh.items) if it[0] == "T"][:7], [1] * 6 + [2])
        sym = [it for it in sh.items if it[0] == "P" and all(100 < x < 106 for x, _ in it[1])]
        self.assertEqual(len(sym), 3); self.assertTrue(all(104 < y < 108 for it in sym for _, y in it[1]))   # composite: position's 3 strokes only, centred on both rows
        lead = [l for l in sh.links if l["kind"] == "leader"]
        self.assertEqual(lead[0]["end"], (x1, 100 + 1.5 * GDT_H))   # from the top row's far end, nearer the feature

    def test_every_symbol_draws(self):
        from drawing import Sheet, gdt_frame, GDT_SYMBOLS
        self.assertEqual(len(GDT_SYMBOLS), 14)
        for sym in GDT_SYMBOLS:
            sh = Sheet(); gdt_frame(sh, (50, 50), [{"symbol": sym, "tol1": "0.1"}])
            self.assertTrue(all(50 < x < 56 and 50 < y < 56 for it in sh.items[2:] if it[0] == "P" for x, y in it[1]), sym)   # inside the symbol cell

    def test_datum_feature_and_sheet_export(self):
        from drawing import Sheet, gdt
        sh = Sheet()
        gdt(sh, [{"kind": "datum", "letter": "A", "at": [200, 150], "to": [210, 120]},
                 {"kind": "frame", "rows": [{"symbol": "flatness", "tol1": "0.01"}], "at": [230, 150]}])
        self.assertEqual(self.texts(sh), ["A", "0.01"])
        self.assertEqual([sh.tag(n)["n"] for n, it in enumerate(sh.items) if it[0] == "T"], [0, 1])
        svg = sh.svg(); self.assertIn("&quot;k&quot;: &quot;gdt&quot;", svg)


class TextSymbolTests(unittest.TestCase):
    """Drafting symbols added to sheet text (SolidWorks' Add Symbol): stroked in PDF and DXF, read back whole."""
    def test_runs_cut_the_text_round_its_symbols(self):
        from drawing import text_runs, TEXT_SYMBOLS
        runs, W = text_runs("Ø11 ⌴ ↧6.4", 3)
        self.assertEqual([r[1] for r in runs], ["Ø11 ", "⌴", " ", "↧", "6.4"])
        self.assertEqual([r[2] is None for r in runs], [True, False, True, False, True])
        self.assertGreater(runs[1][0], 0); self.assertAlmostEqual(runs[2][0], runs[1][0] + TEXT_SYMBOLS["⌴"][0] * 3)
        self.assertAlmostEqual(W, runs[4][0] + __import__("drawing").stringWidth("6.4", "Helvetica", 3))

    def test_pdf_and_dxf_draw_them_and_read_back_the_whole_text(self):
        import tempfile, sheetdata, ezdxf
        from drawing import Sheet, TEXT_SYMBOLS
        t = "12×Ø6.6 ⌴Ø11 ↧6.4 ⌵ □10 ⌒20 ℄ ±0.1 45°"
        sh = Sheet()
        with sh.role(k="note"): sh.text(100, 100, t, 3, "middle", 30)
        with tempfile.TemporaryDirectory() as d:
            sh.dxf(f"{d}/s.dxf"); sh.pdf(f"{d}/s.pdf")
            got = {e: sheetdata.read(f"s.{e}", Path(f"{d}/s.{e}").read_bytes()) for e in ("dxf", "pdf")}
            m = ezdxf.readfile(f"{d}/s.dxf").modelspace()
            self.assertTrue(all(not any(ch in e.dxf.text for ch in TEXT_SYMBOLS) for e in m.query("TEXT")))   # no symbol left to a CAD font
            self.assertGreaterEqual(len(m.query("LWPOLYLINE")), sum(len(TEXT_SYMBOLS[ch][1]) for ch in t if ch in TEXT_SYMBOLS))
        got["svg"] = sheetdata.read("s.svg", sh.svg().encode())
        for e, recs in got.items(): self.assertEqual([(r["t"], r.get("k")) for r in recs], [(t, "note")], e)

    def test_the_dialog_offers_only_symbols_the_server_prints(self):
        import re
        from drawing import TEXT_SYMBOLS
        js = (Path(__file__).parent.parent / "frontend/src/symbols.js").read_text(encoding="utf-8")
        chars = re.findall(r"char: '(.)'", js)
        self.assertEqual(len(chars), 10)
        for ch in chars: self.assertTrue(ch in TEXT_SYMBOLS or ch.encode("cp1252", "ignore"), ch)   # stroked, or in Helvetica


class AlignTests(unittest.TestCase):
    def test_tilted_plate_is_squared_and_picks_follow(self):
        # the plate from the TOP drawing: 300 x 160 x 12, set 1.26° and 0.18° off in its assembly
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
        from OCP.gp import gp_Ax1, gp_Trsf
        from cad import align, bbox, to_part
        plate = cut(BRepPrimAPI_MakeBox(300, 160, 12).Shape(), cyl(39, 20, -1, 2.5, 14))
        t = gp_Trsf(); t.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 1, 0)), math.radians(1.26))
        u = gp_Trsf(); u.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)), math.radians(0.18))
        from OCP.TopAbs import TopAbs_SOLID
        tilted = TopExp_Explorer(BRepBuilderAPI_Transform(plate, u.Multiplied(t), True).Shape(), TopAbs_SOLID).Current()
        tilted = TopoDS.Solid_s(tilted)   # cad.from_parts hands align() a solid
        b = bbox(tilted); self.assertGreater(b[5] - b[2], 18)   # the 18.607 of the generated sheet
        s, tr = align(tilted)
        b = bbox(s); ex = sorted(round(hi - lo, 3) for lo, hi in zip(b[:3], b[3:]))
        self.assertEqual(ex, [12, 160, 300])
        self.assertEqual(len(faces_of(s)), len(faces_of(tilted)))   # the colour list still lines up
        corner = gp_Pnt(300, 160, 12).Transformed(u.Multiplied(t))   # a point picked in the viewer
        p = to_part({"align": tr}, (corner.X(), corner.Y(), corner.Z()))
        self.assertTrue(all(abs(abs(v) - w) < 1e-6 for v, w in zip(p, (300, 160, 12))))
        self.assertIsNone(align(plate)[1])   # a square part is left alone


class SharedRowTests(unittest.TestCase):
    def test_shared_value_line_runs_through_every_hole(self):
        # three holes on one row: the (3x) line starts at the hole furthest from its label and passes the other two
        sh = build_sheet(cut(BRepPrimAPI_MakeBox(80, 40, 10).Shape(), *(cyl(x, 20, -1, 2, 12) for x in (20, 40, 60))))
        ords = [l for l in sh.links if l["kind"] == "ordinate"]
        row = next(l for l in ords if "(CEN) (3x)" in l["label"])
        xs = [next(l["at"][0] for l in ords if l["label"].startswith(f"{x}.000 (CEN)") and "(3x)" not in l["label"]) for x in (20, 40, 60)]
        span = sorted(p[0] for p in row["path"])
        self.assertLessEqual(span[0], min(xs) + 1.01); self.assertGreaterEqual(span[-1], max(xs) - 1.01)   # starts 1 mm off the far centre


class TurnTests(unittest.TestCase):
    def test_turned_view_measures_from_the_other_corner(self):
        from drawing import basis
        self.assertEqual(basis("x180", (0, 0, 0, 40, 30, 20)), ((-1, 0, 0), (0, -1, 0), (0, 0, 1)))
        part, low = cut(box(), cyl(28, 12, -1, 2, 30)), {"x": "min", "y": "min", "z": "min"}
        labs = lambda o: {l["label"].split(" ")[0] for l in build_sheet(part, orient=o, datum=low).links if "(CEN)" in l["label"]}
        self.assertEqual(labs("x"), {"28.000", "12.000"})
        self.assertEqual(labs("x180"), {"12.000", "18.000"})   # 40 - 28 and 30 - 12: the opposite corner is now bottom left
