import asyncio
import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from fastapi import HTTPException

from tolerances import PALETTE, classify, governing, hole_tol, limits, tol_text
from app import DatumPick, DrawingRequest, FILE_RE, SID_RE, app, check_mode, check_orient, read_limited


class _FakeUpload:
    """Just enough of UploadFile for read_limited: async read(n)."""
    def __init__(self, data): self._b = io.BytesIO(data)
    async def read(self, n=-1): return self._b.read(n)


class UploadLimitTests(unittest.TestCase):
    def test_small_file_reads_whole(self):
        data = b"ISO-10303-21;" + b"x" * 3_000_000
        self.assertEqual(asyncio.run(read_limited(_FakeUpload(data), limit_mb=5)), data)

    def test_file_at_limit_passes(self):
        data = b"x" * (1024 * 1024)
        self.assertEqual(len(asyncio.run(read_limited(_FakeUpload(data), limit_mb=1))), len(data))

    def test_oversize_file_gives_413(self):
        with self.assertRaises(HTTPException) as cm:
            asyncio.run(read_limited(_FakeUpload(b"x" * (1024 * 1024 + 1)), limit_mb=1))
        self.assertEqual(cm.exception.status_code, 413)


class UploadWorkerTests(unittest.TestCase):
    def test_upload_and_build_in_worker_processes(self):
        """A STEP file goes through both worker processes: same faces in the same order, and a sheet comes back."""
        import tempfile, app, cad, tolerances
        from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps
        from cad import faces_of
        from test_features import box
        shape = box()
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "p.step")
            w = STEPControl_Writer(); w.Transfer(shape, STEPControl_AsIs); w.Write(path)
            got = cad.from_parts(cad.load_parts(path, dict(tolerances.PALETTE))[1])["comps"][0]   # the hand-over, in this process
            area = lambda f: (g := GProp_GProps(), BRepGProp.SurfaceProperties_s(f, g), round(g.Mass(), 6))[2]
            self.assertEqual([area(f) for f, _ in got["faces"]], [area(f) for f in faces_of(shape)])
            up = _FakeUpload(Path(path).read_bytes()); up.filename = "p.step"
        try:
            sid = asyncio.run(app.upload(up))["sid"]
            body = asyncio.run(app.make(DrawingRequest(sid=sid, comp=0, mode="CT")))
            self.assertIn("<svg", body["svg"])
            self.assertTrue((app.ROOT / sid / body["files"]["dxf"].rsplit("/", 1)[1]).exists())
            with self.assertRaises(HTTPException) as cm: asyncio.run(app.make(DrawingRequest(sid=sid, comp=0, mode="CT", datum={"x": 9999})))
            self.assertEqual(cm.exception.status_code, 422)   # DatumError raised in the geometry process
            app.drop(sid)
        finally:
            for pool in app.POOLS.values(): pool.shutdown()
            app.POOLS.clear()


class PartNameTests(unittest.TestCase):
    def test_bodies_are_named_after_their_product(self):
        """A product with several bodies (a SolidWorks multibody part) names each body; one body keeps the bare name."""
        import tempfile, cad
        from OCP.TDocStd import TDocStd_Document
        from OCP.TCollection import TCollection_ExtendedString
        from OCP.XCAFApp import XCAFApp_Application
        from OCP.XCAFDoc import XCAFDoc_DocumentTool
        from OCP.TDataStd import TDataStd_Name
        from OCP.STEPCAFControl import STEPCAFControl_Writer
        from OCP.STEPControl import STEPControl_AsIs
        from OCP.BRep import BRep_Builder
        from OCP.TopoDS import TopoDS_Compound
        from OCP.TopLoc import TopLoc_Location
        from OCP.gp import gp_Trsf, gp_Vec, gp_Pnt
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
        XCAFApp_Application.GetApplication_s().NewDocument(TCollection_ExtendedString("MDTV-XCAF"), doc)
        st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
        cmp, bb = TopoDS_Compound(), BRep_Builder(); bb.MakeCompound(cmp)
        for x in (0, 20): bb.Add(cmp, BRepPrimAPI_MakeBox(gp_Pnt(x, 0, 0), 10, 10, 10).Shape())
        asm = st.NewShape(); TDataStd_Name.Set_s(asm, TCollection_ExtendedString("ASM"))
        for name, shape in (("HDR", cmp), ("PIN", BRepPrimAPI_MakeBox(2, 2, 9).Shape())):
            lab = st.AddShape(shape, False); TDataStd_Name.Set_s(lab, TCollection_ExtendedString(name))
            t = gp_Trsf(); t.SetTranslation(gp_Vec(0, 50, 0)); st.AddComponent(asm, lab, TopLoc_Location(t))   # placed instance
        st.UpdateAssemblies()
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "a.step"); w = STEPCAFControl_Writer(); w.Transfer(doc, STEPControl_AsIs); w.Write(path)
            names = [c["name"] for c in cad.load_step(path)["comps"]]
        self.assertEqual(sorted(names), ["HDR (body 1)", "HDR (body 2)", "PIN"])


class ToleranceTests(unittest.TestCase):
    def test_exact_palette_rgb_classifies(self):
        for name, rule in PALETTE.items():
            self.assertEqual(classify(rule["rgb"]), name)

    def test_unknown_and_missing_colours(self):
        self.assertIsNone(classify(None))
        self.assertIsNone(classify((10, 10, 10)))

    def test_tolerance_formatting(self):
        self.assertEqual(tol_text(("pm", 0.02)), "±0.02")
        self.assertEqual(tol_text(("sr", 0.005)), "0.005 MAX STEEL REMOVAL/SIDE")
        self.assertEqual(tol_text(("ref", 0)), "TOL: REF 2D DWG")

    def test_governing_chooses_tightest_numeric(self):
        self.assertEqual(governing(["medium_pink", "medium_steel"], "CT"), ("sr", 0.0025))

    def test_hole_tolerance_table(self):
        self.assertEqual(hole_tol(2.5, "CT"), 0.005)
        self.assertEqual(hole_tol(3.0, "CT"), 0.01)    # 3.00 is in the second row
        self.assertEqual(hole_tol(4.0, "NCT"), 0.01)
        self.assertEqual(hole_tol(2.5, "PROTO"), 0.005)  # reference 3050: Ø2.500 +0.005 on the proto tool too

    def test_steel_safe_direction(self):
        self.assertEqual(limits("pocket", ("pm", .01)), (.01, 0))     # removal opens a pocket
        self.assertEqual(limits("radius", ("sr", .005)), (.005, 0))
        self.assertEqual(limits("mating", ("pm", .005)), (.005, 0))   # e.g. 15.870 +0.005/0
        self.assertEqual(limits("shutoff", ("pm", .01)), (0, -.01))   # removal lowers a shut-off face
        self.assertEqual(limits("boss", ("sr", .01)), (0, -.01))
        self.assertEqual(limits("face", ("pm", .1)), (.1, -.1))
        self.assertEqual(limits("face", ("sr", .005)), (0, -.005))
        self.assertIsNone(limits("hole", ("ref", 0)))

    def test_governing_defaults_when_no_colour(self):
        self.assertEqual(governing([], "PROTO"), ("pm", 0.1))


class ApiValidationTests(unittest.TestCase):
    def test_valid_drawing_request(self):
        req = DrawingRequest(sid="0123456789", comp=0, mode="CT", meta={})
        self.assertEqual(req.mode, "CT")

    def test_gdt_is_checked_at_the_boundary(self):
        ok = lambda **g: DrawingRequest(sid="0123456789", comp=0, mode="CT", gdt=[{"at": [100, 100], **g}])
        row = lambda **r: {"symbol": "position", "tol1": "Ø0.02(M)", **r}
        req = ok(kind="frame", rows=[row(tol2="0.01(ST)", datums=["A", "B-C", "C(M)"]), row(tol1="Ø.001", datums=["C"])],
                 composite=True, below="2X", to=[90, 80])
        self.assertEqual(req.gdt[0].rows[0].datums, ["A", "B-C", "C(M)"])
        for t in ("0.02", "SØ0.05(M)(T)", ".005(F)(P)(U)", "0,1(S)"): ok(kind="frame", rows=[row(tol1=t)])
        ok(kind="datum", letter="A", to=[90, 80])
        for bad in ({"kind": "frame"},                                             # a frame needs a row
                    {"kind": "frame", "rows": [row(tol1="")]},                   # and a tolerance
                    {"kind": "frame", "rows": [row(symbol="wobble")]},           # not one of the 14 symbols
                    {"kind": "frame", "rows": [row(tol1="1e9")]},                # a number, nothing else
                    {"kind": "frame", "rows": [row(tol1="0.02(X)")]},            # not a modifier
                    {"kind": "frame", "rows": [row(tol1="(M)0.02")]},            # modifiers after the value
                    {"kind": "frame", "rows": [row()] * 3},                      # two frames at most
                    {"kind": "frame", "rows": [row(datums=["A", "B", "C", "D"])]},   # three datums at most
                    {"kind": "frame", "rows": [row(datums=["A(T)"])]},           # a datum takes M, L or S
                    {"kind": "frame", "rows": [row(datums=["<b>"])]},
                    {"kind": "frame", "rows": [row()], "below": "a\nb"},
                    {"kind": "frame", "rows": [row()], "symbol": "position"},     # the old one-row shape
                    {"kind": "datum", "letter": "a1"},
                    {"kind": "datum", "at": [100, 5000]}):                       # off the sheet
            with self.assertRaises(ValueError, msg=bad): ok(**bad)

    def test_rejects_bad_mode_and_negative_component(self):
        with self.assertRaises(ValueError):
            DrawingRequest(sid="0123456789", comp=0, mode="BAD", meta={})
        with self.assertRaises(ValueError):
            DrawingRequest(sid="0123456789", comp=-1, mode="CT", meta={})
        with self.assertRaises(ValueError):
            DrawingRequest(sid="0123456789", comp=0, mode="CT", orient="q")
        with self.assertRaises(ValueError):
            DrawingRequest(sid="0123456789x", comp=0, mode="CT")   # sid must be exactly 10 hex chars
        with self.assertRaises(ValueError):
            DrawingRequest(sid="0123456789", comp=0, mode="CT", custom_dims=[{"a": [1, 2, 3], "b": [1, 2, 3]}])   # zero length
        with self.assertRaises(ValueError):
            DrawingRequest(sid="0123456789", comp=0, mode="CT", custom_dims=[{"a": [1, 2], "b": [1, 2, 3]}])

    def test_text_edits_apply_only_where_text_matches(self):
        from drawing import Sheet
        with self.assertRaises(ValueError):
            DrawingRequest(sid="0123456789", comp=0, mode="CT", text_edits=[{"i": 0, "was": "a", "text": "x" * 81}])
        sh = Sheet(); sh.text(10, 10, "12.000"); sh.line(0, 0, 1, 1); sh.text(20, 20, "NOTE"); sh.text(30, 30, "R5")
        edits = [{"i": 0, "was": "12.000", "text": "12.500", "dx": 1, "dy": 0},
                 {"i": 1, "was": "NOTE", "text": "", "dx": 0, "dy": 0},
                 {"i": 2, "was": "R6", "text": "R7", "dx": 0, "dy": 0}]   # stale: text 2 reads R5
        self.assertEqual(sh.edit(edits), 2)
        svg = sh.svg()
        self.assertIn('data-i="0" x="11.00"', svg); self.assertIn(">12.500<", svg)
        self.assertNotIn("NOTE", svg); self.assertIn('data-i="2"', svg); self.assertIn(">R5<", svg)   # index 2 kept after the hidden one

    def test_moved_label_keeps_text_and_moves_as_one(self):
        from drawing import Sheet
        sh = Sheet(); sh.text(5, 5, "NOTE"); sh.dtext(50, 50, "12.000", ("lim", (.02, 0, False)), anchor="start")
        svg = sh.svg()
        self.assertNotIn('data-i="0" data-g', svg)   # a plain note is no measurement label
        self.assertEqual(len({x.split('"')[0] for x in svg.split('data-g="')[1:]}), 1)   # value + tolerance stack: one label
        self.assertEqual(sh.edit([{"i": 1, "was": "12.000", "text": None, "dx": 0, "dy": 4}]), 1)
        self.assertIn('y="{:.2f}" font-size="3.50" text-anchor="start">12.000<'.format(609.6 - 54), sh.svg())   # moved 4 mm up, value unchanged

    def test_witness_line_follows_a_moved_label(self):
        from drawing import Sheet
        sh = Sheet(); sh.ordinates([(100, 50, "25.000", ("none", 0))], "top", 80)
        line = lambda: next(it[1] for it in sh.items if it[0] == "P" and it[2] == "DIM_WITNESS")
        before = line()
        sh.edit([{"i": 0, "was": "25.000", "text": None, "dx": 6, "dy": 3}])
        after = line()
        self.assertEqual(after[:2], [(100, 51), (100, 82)])   # square to the part up to the knee: the feature end stays
        self.assertEqual(after[-1], (before[-1][0] + 6, before[-1][1] + 3))   # the end reaches the moved label

    def test_datum_presets_and_axes(self):
        mk = lambda d: DrawingRequest(sid="0123456789", comp=0, mode="CT", datum=d).opts()["datum"]
        self.assertEqual(mk("corner"), "corner")
        self.assertEqual(mk({"x": "min", "y": "centre", "z": 2.5}), {"x": "min", "y": "centre", "z": 2.5})
        self.assertEqual(mk({}), {"x": "max", "y": "max", "z": "min"})   # the mold-standard corner
        for bad in ("left", {"x": "left"}, {"x": -1}, {"x": 1e6}, {"w": "min"}):
            with self.assertRaises(ValueError): mk(bad)

    def test_datum_pick_validation(self):
        DatumPick(sid="0123456789", comp=0, point=[1, 2, 3])
        for bad in ([1, 2], [1, 2, 3, 4], [1, 2, 1e9], ["a", 2, 3]):
            with self.assertRaises(ValueError): DatumPick(sid="0123456789", comp=0, point=bad)

    def test_file_route_allowlist(self):
        self.assertTrue(SID_RE.fullmatch("0123456789"))
        self.assertTrue(FILE_RE.fullmatch("drawing_12_PROTO_0123abcd.pdf"))
        self.assertTrue(FILE_RE.fullmatch("drawing_12_CT_ffffffff.svg"))
        self.assertFalse(FILE_RE.fullmatch("drawing_12_PROTO.pdf"))          # no options hash
        self.assertFalse(FILE_RE.fullmatch("drawing_12_CT_auto_hid.svg"))    # old name
        self.assertFalse(FILE_RE.fullmatch("../in.step"))
        self.assertFalse(FILE_RE.fullmatch("drawing_12_BAD.pdf"))


class TitleBlockTests(unittest.TestCase):
    def req(self, **meta): return DrawingRequest(sid="0123456789", comp=0, mode="CT", meta=meta)

    def test_fields_and_revisions_validate(self):
        r = self.req(drawn_by="HK", revisions=[{"rev": "01", "description": "initial", "date": "01JAN26"},
                                               {"rev": "02", "description": "part area modified"}])
        self.assertEqual(r.opts()["meta"]["revisions"][1]["description"], "part area modified")
        for bad in ({"drawn_by": "x" * 41}, {"nickname": "x"}, {"revisions": [{"rev": "12345", "description": "x"}]},
                    {"revisions": [{"rev": "1", "description": "x"}] * 5}):
            with self.assertRaises(ValueError): self.req(**bad)

    def test_fields_reach_the_sheet(self):
        from test_features import box, comp
        from drawing import build
        meta = self.req(company="ACME", file_name="part.stp", checked_by="QA", quantity="02",
                        revisions=[{"rev": "01", "description": "initial"}, {"rev": "02", "description": "part area modified"}]).opts()["meta"]
        texts = [it[3] for it in build(comp(box()), "CT", meta)[0].items if it[0] == "T"]
        for t in ("ACME", "FILE NAME: part.stp", "QA", "02", "INITIAL", "PART AREA MODIFIED", "GENERAL TOLERANCE"):
            self.assertIn(t, texts)
        self.assertNotIn("APTIV", texts)


class EngravingTests(unittest.TestCase):
    def req(self, **e): return DrawingRequest(sid="0123456789", comp=0, mode="CT", engraving=e)

    def test_defaults_and_ranges(self):
        e = self.req(cavities=["1A-8A", "9B"]).opts()["engraving"]
        self.assertEqual((e["height"], e["depth"], e["mirrored"]), (1.0, 0.1, False))
        self.assertIsNone(DrawingRequest(sid="0123456789", comp=0, mode="CT").engraving)
        for bad in ({"height": 0}, {"depth": -1}, {"height": 50}, {"cavities": ["1a"]}, {"cavities": ["<x>"]},
                    {"cavities": ["1A"] * 33}, {"font": "x"}):
            with self.assertRaises(ValueError): self.req(**bad)

    def test_table_on_sheet(self):
        from test_features import box, build_sheet
        e = self.req(height=1.5, mirrored=True, cavities=["1A-8A"]).opts()["engraving"]
        texts = [it[3] for it in build_sheet(box(), engraving=e).items if it[0] == "T"]
        for t in ("ENGRAVING", "1.50 mm", "0.10 mm", "YES", "1A-8A"): self.assertIn(t, texts)
        self.assertNotIn("ENGRAVING", [it[3] for it in build_sheet(box()).items if it[0] == "T"])


class ComponentDrawingTests(unittest.TestCase):
    def test_mode_is_case_insensitive(self):
        self.assertEqual(check_mode("ct"), "CT")
        self.assertEqual(check_mode("proto"), "PROTO")

    def test_bad_mode_and_orientation_give_422(self):
        for bad in ("BAD", "", None):
            with self.assertRaises(HTTPException) as cm:
                check_mode(bad)
            self.assertEqual(cm.exception.status_code, 422)
        with self.assertRaises(HTTPException) as cm:
            check_orient("q")
        self.assertEqual(cm.exception.status_code, 422)

    def test_known_orientations_pass(self):
        for value, expected in (("auto", "auto"), ("X", "x"), ("y", "y"), ("Z", "z"), ("Auto180", "auto180")):
            self.assertEqual(check_orient(value), expected)

    def test_hidden_lines_default_on(self):
        self.assertTrue(DrawingRequest(sid="0123456789", comp=0, mode="PROTO").hidden)
        self.assertFalse(DrawingRequest(sid="0123456789", comp=0, mode="PROTO", hidden=False).hidden)

    def test_component_routes_registered(self):
        paths = {getattr(r, "path", "") for r in app.routes}
        self.assertIn("/api/models/{sid}/parts", paths)
        self.assertIn("/api/models/{sid}/parts/{part}/drawing", paths)

class ColourTableTests(unittest.TestCase):
    """Adding colours in the app: validation, clashes, saving to disk, and the rule reaching the sheet."""
    def setUp(self):
        import tempfile, tolerances
        self.t = tolerances; self.dir = tempfile.TemporaryDirectory(); self.path = Path(self.dir.name) / "colours.json"
        self.saved = (tolerances.CUSTOM_FILE, dict(tolerances.PALETTE), set(tolerances.FUNCTIONAL), tolerances._custom)
        tolerances.CUSTOM_FILE = self.path; tolerances._custom = []
        tolerances.PALETTE.clear(); tolerances.PALETTE.update({k: dict(p) for k, (p, _) in tolerances.DEFAULTS.items()})   # not the colours added on this PC
        tolerances.FUNCTIONAL.clear(); tolerances.FUNCTIONAL.update(k for k, (_, f) in tolerances.DEFAULTS.items() if f)

    def tearDown(self):
        t = self.t; t.CUSTOM_FILE, pal, fun, t._custom = self.saved
        t.PALETTE.clear(); t.PALETTE.update(pal); t.FUNCTIONAL.clear(); t.FUNCTIONAL.update(fun); self.dir.cleanup()

    def body(self, **kw):
        from app import Colour
        d = dict(name="Wire cut", nx=211, rgb="#7F3FBF", area="Wire cut pocket", remark="", functional=True,
                 tol={"PROTO": {"kind": "pm", "value": .005}, "NCT": {"kind": "pm", "value": .005}, "CT": {"kind": "sr", "value": .003}})
        d.update(kw); return Colour(**d)

    def test_add_saves_and_classifies(self):
        from app import add_colour, colours
        row = add_colour(self.body())
        self.assertEqual((row["key"], row["name"], row["area"], row["builtin"]), ("wire_cut", "WIRE CUT", "WIRE CUT POCKET", False))
        self.assertEqual(row["tol"]["CT"]["text"], "0.003 MAX STEEL REMOVAL/SIDE")
        self.assertEqual(colours()["colours"][-1]["key"], "wire_cut")
        self.assertEqual(classify((127, 63, 191)), "wire_cut")      # faces in that colour now match it
        self.assertEqual(governing(["wire_cut"], "PROTO"), ("pm", .005))
        self.assertIn("wire_cut", self.t.FUNCTIONAL)
        self.t.PALETTE.pop("wire_cut"); self.t.load_custom(self.path)   # as after a restart
        self.assertEqual(self.t.PALETTE["wire_cut"]["CT"], ("sr", .003))

    def test_clashes_give_409(self):
        from app import add_colour
        for kw in ({"name": "Orange"}, {"nx": 78}, {"rgb": "#FF9900"}):
            with self.assertRaises(HTTPException) as cm: add_colour(self.body(**kw))
            self.assertEqual(cm.exception.status_code, 409, kw)
        self.assertFalse(self.path.exists())   # nothing written

    def test_validation(self):
        from pydantic import ValidationError
        for kw in ({"rgb": "red"}, {"nx": 0}, {"name": ""}, {"area": "x" * 41}, {"colour": "x"},
                   {"tol": {"PROTO": {"kind": "pm", "value": 0}, "NCT": {"kind": "ref"}, "CT": {"kind": "ref"}}},
                   {"tol": {"PROTO": {"kind": "ref"}, "NCT": {"kind": "ref"}}}):
            with self.assertRaises(ValidationError, msg=kw): self.body(**kw)
        self.assertEqual(self.body(tol={m: {"kind": "ref", "value": .5} for m in ("PROTO", "NCT", "CT")}).tol.CT.value, 0)

    def test_unreadable_file_is_not_overwritten(self):
        from app import add_colour
        self.path.write_text("{not json", encoding="utf-8"); self.t.load_custom(self.path)
        with self.assertRaises(HTTPException) as cm: add_colour(self.body())
        self.assertEqual(cm.exception.status_code, 503)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{not json")

    def test_bad_row_applies_nothing(self):
        """A file whose second row is broken must not leave the first row active."""
        good = dict(key="orange", name="ORANGE", nx=78, rgb=[255, 153, 0], area="X", remark="", functional=True,
                    tol={m: ["pm", .5] for m in ("PROTO", "NCT", "CT")})
        self.path.write_text(json.dumps([good, {"key": "broken"}]), encoding="utf-8"); self.t.load_custom(self.path)
        self.assertEqual(self.t.PALETTE["orange"]["PROTO"], ("pm", .02))   # still the built-in value
        self.assertIsNone(self.t._custom)                                  # changes stay blocked

    def test_edit_and_delete(self):
        from app import add_colour, edit_colour, delete_colour
        add_colour(self.body())
        row = edit_colour("wire_cut", self.body(name="Wire cut", nx=211, area="Edited", functional=False,
                                                 tol={m: {"kind": "ref"} for m in ("PROTO", "NCT", "CT")}))
        self.assertEqual((row["area"], row["tol"]["CT"]["text"], row["functional"]), ("EDITED", "TOL: REF 2D DWG", False))
        self.assertNotIn("wire_cut", self.t.FUNCTIONAL)
        with self.assertRaises(HTTPException) as cm: edit_colour("wire_cut", self.body(nx=78))   # clash with orange
        self.assertEqual(cm.exception.status_code, 409)
        self.t.PALETTE.pop("wire_cut"); self.t.load_custom(self.path)   # the edit was saved
        self.assertEqual(self.t.PALETTE["wire_cut"]["area"], "EDITED")
        delete_colour("wire_cut")
        self.assertNotIn("wire_cut", self.t.PALETTE)
        self.assertEqual(self.path.read_text(encoding="utf-8").strip(), "[]")
        self.assertEqual(governing(["wire_cut"], "CT"), governing([], "CT"))   # faces still carrying it: general tolerance

    def test_edit_builtin_then_reset(self):
        from app import edit_colour, delete_colour, colours
        old = dict(self.t.PALETTE["orange"])
        with self.assertRaises(HTTPException) as cm: delete_colour("orange")   # never edited: nothing to reset
        self.assertEqual(cm.exception.status_code, 403)
        row = edit_colour("orange", self.body(name="Orange", nx=78, rgb="#FF9900", area="Part area",
                                               tol={m: {"kind": "pm", "value": .03} for m in ("PROTO", "NCT", "CT")}))
        self.assertEqual((row["tol"]["CT"]["text"], row["builtin"], row["edited"]), ("±0.03", True, True))
        self.assertEqual(colours()["colours"][0]["key"], "orange")   # keeps its place in the table
        self.t.PALETTE["orange"] = old; self.t.load_custom(self.path)   # as after a restart
        self.assertEqual(self.t.PALETTE["orange"]["CT"], ("pm", .03))
        delete_colour("orange")
        self.assertEqual(self.t.PALETTE["orange"], old)
        self.assertFalse(colours()["colours"][0]["edited"])
        self.assertIn("orange", self.t.FUNCTIONAL)

    def test_unknown_keys_are_refused(self):
        from app import edit_colour, delete_colour
        for fn, args in ((delete_colour, ("nope",)), (edit_colour, ("nope", self.body())), (delete_colour, ("../x",))):
            with self.assertRaises(HTTPException, msg=args[0]) as cm: fn(*args)
            self.assertEqual(cm.exception.status_code, 404, args[0])

    def test_new_colour_in_sheet_legend(self):
        from app import add_colour
        from drawing import build
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from cad import faces_of
        add_colour(self.body()); s = BRepPrimAPI_MakeBox(10, 10, 10).Shape()
        legend = build({"name": "p", "solid": s, "faces": [(f, "wire_cut") for f in faces_of(s)]}, "CT")[1]
        self.assertIn("WIRE CUT (211)  WIRE CUT POCKET:  0.003 MAX STEEL REMOVAL/SIDE", legend)
        from app import delete_colour
        delete_colour("wire_cut")   # the part was loaded with that colour: it still builds, without the row
        comp = {"name": "p", "solid": s, "faces": [(f, "wire_cut") for f in faces_of(s)]}
        self.assertFalse(any("WIRE CUT" in r for r in build(comp, "CT")[1]))

    def test_loaded_model_takes_new_colour(self):
        """A model read before its colour existed matches it at its next call, past the old caches."""
        import app, worker
        from drawing import build
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from cad import faces_of
        s = BRepPrimAPI_MakeBox(10, 10, 10).Shape(); fs = faces_of(s)
        comp = {"name": "p", "solid": s, "rgb": [(127, 63, 191)] * len(fs), "faces": [(f, None) for f in fs]}
        build(comp, "CT")   # fills the per-part caches with the old (no colour) codes
        worker.MODELS["f" * 10] = {"comps": [comp]}
        try:
            self.assertEqual(worker.parts("f" * 10, *app.palette())[0]["colours"], [])
            app.add_colour(self.body())
            self.assertEqual(worker.parts("f" * 10, *app.palette())[0]["colours"], ["wire_cut"])
        finally: worker.MODELS.pop("f" * 10); worker.SEEN = None
        self.assertIn("WIRE CUT (211)  WIRE CUT POCKET:  0.003 MAX STEEL REMOVAL/SIDE", build(comp, "CT")[1])

class SheetDataTests(unittest.TestCase):
    """Reading uploaded sheets: printed dimension text, file checks, and an untagged SVG."""
    def test_dimension_text_is_parsed(self):
        from sheetdata import parse_dim
        self.assertEqual(parse_dim("2×Ø8.000"), {"count": 2, "feature": "Hole Ø", "nominal": 8.0, "pm": None, "note": ""})
        d = parse_dim("12.000 (CEN) (2x) ±0.02")
        self.assertEqual((d["count"], d["nominal"], d["pm"], d["note"]), (2, 12.0, 0.02, "CEN"))
        self.assertEqual(parse_dim("CH 0.500×45°")["feature"], "Chamfer")
        self.assertEqual(parse_dim("-3.2 (INT)")["nominal"], -3.2)
        self.assertIsNone(parse_dim("NOTES:"))

    def test_bad_files_are_refused(self):
        from sheetdata import SheetError, read
        for name, data in (("a.step", b"ISO-10303"), ("a.pdf", b"<svg/>"), ("a.pdf", b"%PDF-1.4 no data"),
                           ("a.svg", b'<!DOCTYPE svg [<!ENTITY x "y">]><svg>&x;</svg>')):
            with self.assertRaises(SheetError, msg=name): read(name, data)

    def test_outside_pdf_gives_its_text_and_data_survives_a_utf16_rewrite(self):
        import base64, zlib
        from reportlab.pdfgen import canvas
        from sheetdata import PDF_KEY, read, source, tables
        b = io.BytesIO(); c = canvas.Canvas(b); c.drawString(100, 700, "Ø6.000 THRU"); c.save()
        recs = read("x.pdf", b.getvalue()); self.assertEqual(source(recs), "text")
        self.assertEqual({n: rows for n, _, rows in tables(recs)}["Dimensions"][0][3:6], ["Hole Ø", 1, 6.0])
        packed = PDF_KEY + base64.b64encode(zlib.compress(json.dumps([{"t": "40.0", "x": 1, "y": 2, "h": 2.5, "r": 0, "k": "ordinate"}]).encode())).decode()
        pdf = b"%PDF-1.4\n<< /Keywords <" + ("\ufeff" + packed).encode("utf-16-be").hex().encode() + b"> >>"
        recs = read("y.pdf", pdf); self.assertEqual((source(recs), recs[0]["t"]), ("tags", "40.0"))

    def test_untagged_svg_still_gives_its_dimensions(self):
        from sheetdata import read, tables
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><text x="10" y="40" font-size="3">R1.500 (TYP)</text><text x="1" y="1">TITLE</text></svg>'
        t = {n: rows for n, _, rows in tables(read("x.svg", svg))}
        self.assertEqual(t["Dimensions"][0][3:6], ["Radius", 1, 1.5]); self.assertEqual(len(t["All text"]), 2)
        self.assertEqual(t["All text"][0][8], 10.0)   # y flipped to sheet mm, up from the bottom

    def test_hostile_sheets_are_contained(self):
        import xml.dom.minidom, zipfile
        from sheetdata import SheetError, parse_dim, read
        import xlsx
        svg = b'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><text x="10" y="40" data-tag='{"k":"ordinate","x":"1\\" onclick=x"}'>40.0</text></svg>'''
        self.assertEqual(read("a.svg", svg)[0]["x"], 10.0)   # a tag never replaces the drawn place
        self.assertIsNone(parse_dim("15.12.2026"))           # a dotted date is no dimension
        with self.assertRaises(SheetError):                   # DOCTYPE pushed past a long comment
            read("a.svg", b"<!--<svg " + b"a" * 70000 + b'--><!DOCTYPE svg [<!ENTITY x "y">]><svg><text>&x;</text></svg>')
        z = zipfile.ZipFile(io.BytesIO(xlsx.workbook([('a"b', ["h"], [[float("nan")]]), ("A\"B", ["h"], [[1]])])))
        book = xml.dom.minidom.parseString(z.read("xl/workbook.xml"))
        self.assertEqual([s.getAttribute("name") for s in book.getElementsByTagName("sheet")], ['a"b', 'A"B~2'])
        self.assertNotIn(b"nan", z.read("xl/worksheets/sheet1.xml"))

    def test_api_returns_a_workbook(self):
        from app import sheet_to_excel
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><text x="10" y="40">40.0</text></svg>'
        up = _FakeUpload(svg); up.filename = "part 1.svg"
        r = asyncio.run(sheet_to_excel(up))
        self.assertIn('filename="part_1.xlsx"', r.headers["content-disposition"]); self.assertEqual(r.body[:2], b"PK")
        up = _FakeUpload(b"hi"); up.filename = "a.txt"
        with self.assertRaises(HTTPException) as e: asyncio.run(sheet_to_excel(up))
        self.assertEqual(e.exception.status_code, 422)

    def test_api_reads_a_sheet_and_writes_reviewed_tables(self):
        from app import sheet_read, tables_to_excel, Workbook
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><text x="10" y="40" font-size="3">R1.500 (TYP)</text></svg>'
        up = _FakeUpload(svg); up.filename = "x.svg"
        r = asyncio.run(sheet_read(up))
        self.assertEqual((r["kind"], r["source"], r["view"]), ("svg", "text", [0, 0, 100, 50]))
        dims = next(t for t in r["sheets"] if t["name"] == "Dimensions"); self.assertEqual(dims["rows"][0][5], 1.5)
        x = tables_to_excel(Workbook(name="x.svg", sheets=[{"name": "Dimensions", "header": ["Nominal"], "rows": [[1.5], ["n/a"]]}]))
        self.assertEqual(x.body[:2], b"PK")
        with self.assertRaises(ValueError): Workbook(name="x", sheets=[{"name": "D", "header": [], "rows": [["x" * 2001]]}])
        Workbook(name="x", sheets=[{"name": "All text", "header": ["t"], "rows": [["a"]] * 30000}])   # big sheets export
        up = _FakeUpload(svg.replace(b'"0 0 100 50"', b'"0 0..1 100 50"')); up.filename = "x.svg"
        self.assertIsNone(asyncio.run(sheet_read(up))["view"])   # a broken viewBox: no frame, not a 500

class AuditFixTests(unittest.TestCase):
    """Fixes from the 2026-12-17 audit: no stale sheet after a colour change, stable text numbers, honest 404s, crash cleanup."""

    def test_colour_change_during_a_build_is_not_served(self):
        import app
        sid = "a" * 10; app.SESS[sid] = dict(file_name="", names=["p"]); calls = []
        async def fake_run_in(pool, fn, *args):
            calls.append(1)
            if len(calls) == 1: app.PALETTE_GEN[0] += 1   # a colour edit lands while the first build runs
            return f"<svg>{len(calls)}</svg>", [], None, None
        real, app.run_in = app.run_in, fake_run_in
        try:
            opts = DrawingRequest(sid=sid, comp=0, mode="CT").opts()
            body = asyncio.run(app.make_drawing(sid, 0, "CT", opts))
            self.assertEqual(body["svg"], "<svg>2</svg>")   # built again with the new colours
            self.assertTrue(all(k[4] == app.PALETTE_GEN[0] for k in app.DRAWINGS))
        finally: app.run_in = real; app.drop(sid)

    def test_title_block_rows_do_not_shift_later_texts(self):
        from test_features import box, comp
        from drawing import build
        c = comp(box())
        def notes_i(**meta):
            ts = [it[3] for it in build(c, "CT", meta)[0].items if it[0] == "T"]
            return ts.index("NOTES:")
        one = notes_i()
        self.assertEqual(one, notes_i(revisions=[dict(rev=str(i), description="x", date="") for i in range(4)],
                                      general_tol=[dict(places="1", tol="2")]))

    def test_unknown_model_is_404_and_other_errors_are_not(self):
        import app, worker
        with self.assertRaises(worker.UnknownModel): worker.parts("b" * 10, *app.palette())
        class Pool:
            def __init__(self, exc): self.exc = exc
            def submit(self, *a, **k): raise self.exc
        for exc, code in ((worker.UnknownModel("x"), 404),):
            app.POOLS["geo"] = Pool(exc)
            with self.assertRaises(HTTPException) as cm: asyncio.run(app.run_in("geo", worker.parts))
            self.assertEqual(cm.exception.status_code, code)
        app.POOLS["geo"] = Pool(KeyError("bug"))
        with self.assertRaises(KeyError): asyncio.run(app.run_in("geo", worker.parts))   # a real bug is not a 404
        app.POOLS.pop("geo", None)

    def test_geometry_crash_drops_uploads_and_their_files(self):
        import app
        from concurrent.futures.process import BrokenProcessPool
        sid = "c" * 10; app.SESS[sid] = dict(file_name="", names=["p"]); (app.ROOT / sid).mkdir(exist_ok=True)
        class Pool:
            def submit(self, *a, **k): raise BrokenProcessPool("gone")
        app.POOLS["geo"] = Pool()
        with self.assertRaises(HTTPException) as cm: asyncio.run(app.run_in("geo", print))
        self.assertEqual(cm.exception.status_code, 503)
        self.assertNotIn(sid, app.SESS); self.assertFalse((app.ROOT / sid).exists())


if __name__ == "__main__":
    unittest.main()
