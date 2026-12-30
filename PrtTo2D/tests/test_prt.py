"""Reading .prt files without NX. The small checks use made-up bytes; set PRT_SAMPLES to a folder of real, fully coloured parts to load those too."""
import asyncio, io, json, math, os, struct, sys, tempfile, types, unittest, zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi import HTTPException
import app, cad, drawing, nxpackage, nxprt, prt
from test_core import _FakeUpload
from tolerances import PALETTE, classify


def zipped(**files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in files.items(): z.writestr(f"../sub/{n}.prt", d)
    return b.getvalue()


def _brep(shape):
    from OCP.BinTools import BinTools, BinTools_FormatVersion
    b = io.BytesIO(); BinTools.Write_s(shape, b, False, False, BinTools_FormatVersion.BinTools_FormatVersion_CURRENT); return b.getvalue()

class FakeNX:
    """Stands in for NXOpen: records the lines and notes nx_sheet.py makes. Its font is 1.5 x wider than Helvetica, and it places a
    note's text a little off, as a real NX may: the journal has to measure and correct both."""
    def __init__(self):
        from reportlab.pdfbase.pdfmetrics import stringWidth
        P = lambda x, y, z: types.SimpleNamespace(X=x, Y=y, Z=z); self.lines, self.notes, self.styles, self.saved = [], [], [], False; fake = self
        self.offset = [0.0, 0.0]
        class Note:
            @property
            def box(n):
                L = 1.5 * stringWidth(n.t.replace("<<", "<"), "Helvetica", n.size); H = n.size; r = math.radians(n.angle); o = n.AnnotationOrigin
                x, y = o.X + 1.3, o.Y - .7   # lower left corner
                return (x - H * math.sin(r), y + H * math.cos(r), 0), L, H
        class NoteBuilder(mock.MagicMock):
            def Commit(b):
                n = Note(); n.Tag = n; n.t = b.Text.TextBlock.SetText.call_args[0][0][0]; look = b.Style.LetteringStyle
                n.size, n.angle, n.AnnotationOrigin = look.GeneralTextSize, look.Angle, b.Origin.Origin.SetValue.call_args[0][2]; fake.notes.append(n); return n
        view = mock.MagicMock(); view.GetDrawingReferencePoint.side_effect = lambda: P(457.2 + fake.offset[0], 304.8 + fake.offset[1], 0)
        view.SetDrawingReferencePoint.side_effect = lambda p: fake.offset.__setitem__(slice(None), [p.X - 457.2, p.Y - 304.8])
        part = self.part = mock.MagicMock(); top = mock.MagicMock(); top.Name = "Top"; part.ModelingViews = [top]
        part.Curves.CreateLine.side_effect = lambda a, b: fake.lines.append(((a.X, a.Y), (b.X, b.Y))) or fake.lines[-1]
        part.Annotations.CreateDraftingNoteBuilder.side_effect = lambda _: NoteBuilder(); part.DraftingViews.CreateBaseViewBuilder.return_value.Commit.return_value = view
        class Sheets(list):
            def DrawingSheetBuilder(s, _): b = mock.MagicMock(); b.Commit.side_effect = lambda: s.append(mock.MagicMock(Height=b.Height, Length=b.Length)); return b
        part.DrawingSheets = Sheets()
        nx = self.module = mock.MagicMock(); nx.Point3d = P; s = nx.Session.GetSession.return_value; uf = nx.UF.UFSession.GetUFSession.return_value
        s.Parts.NewBaseDisplay.side_effect = lambda dst, unit: Path(dst).write_bytes(b"nx") and part
        s.UpdateManager.AddObjectsToDeleteList.side_effect = lambda ns: [fake.notes.remove(n) for n in ns]
        uf.View.MapModelToDrawing.side_effect = lambda tag, p: [p[0] + 8 + fake.offset[0], p[1] - 5 + fake.offset[1]]   # NX starts the view somewhere else
        uf.Drf.AskAnnotationTextBox.side_effect = lambda n: n.box

    def run(self, sheet, out):
        import contextlib, runpy
        mods = {"NXOpen": self.module, "NXOpen.Annotations": self.module.Annotations, "NXOpen.Drawings": self.module.Drawings, "NXOpen.UF": self.module.UF, "NXOpen.Preferences": self.module.Preferences}
        log = io.StringIO()
        with mock.patch.dict(sys.modules, mods), mock.patch.object(sys, "argv", ["nx_sheet.py", str(sheet), str(out)]), contextlib.redirect_stdout(log):
            runpy.run_path(str(nxpackage.JOURNAL), run_name="__main__")
        return log.getvalue()


class PrtOutputTests(unittest.TestCase):
    def tearDown(self):
        for p in app.POOLS.values(): p.shutdown()
        app.POOLS.clear()

    def test_edits_and_measured_dimensions_reach_the_prt(self):
        """STEP upload -> sheet with a changed, a moved, a hidden text, a GD&T frame and a measured dimension -> what NX is told to draw."""
        import re
        from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
        from test_features import box, cut, cyl
        with tempfile.TemporaryDirectory() as d:
            w = STEPControl_Writer(); w.Transfer(cut(box(), cyl(20, 15, -1, 3, 22)), STEPControl_AsIs); w.Write(f"{d}/a.step"); data = Path(d, "a.step").read_bytes()
        async def go():
            up = _FakeUpload(data); up.filename = "a.step"; sid = (await app.upload(up))["sid"]
            draw = lambda **k: app.make(app.DrawingRequest(sid=sid, comp=0, mode="CT", **k))
            first = await draw(); T = [(int(i), t) for i, t in re.findall(r'data-i="(\d+)"[^>]*>([^<]*)<', first["svg"])]
            at = lambda s: next(x for x in T if x[1] == s)
            e = [dict(i=at("THRU")[0], was="THRU", text="DRILL < 6", dx=0, dy=0), dict(i=at("METRIC MOLD DESIGN")[0], was="METRIC MOLD DESIGN", text="", dx=0, dy=0),
                 dict(i=at("COMPUTER GRAPHICS")[0], was="COMPUTER GRAPHICS", text=None, dx=-30, dy=12)]
            e.append(dict(i=at("UNMARKED DIMENSION REFER TO 3D")[0], was="UNMARKED DIMENSION REFER TO 3D", text="SEE 3D", dx=0, dy=0))
            second = await draw(text_edits=e, gdt=[dict(kind="frame", rows=[dict(symbol=next(iter(drawing.GDT_SYMBOLS)), tol1="0.123")], at=[300, 300])], custom_dims=[dict(a=[0, 0, 0], b=[40, 30, 20])])
            return sid, first, second
        sid, first, second = asyncio.run(go()); fakes = []
        def run(folder, sheet, out, model):
            f = FakeNX(); fakes.append(f); (folder / "nx.log").write_text(f.run(sheet, out), encoding="utf-8")
        with mock.patch.object(nxpackage, "runner", return_value=Path("nx")), mock.patch.object(nxpackage, "_run", run):
            made = [asyncio.run(app.make_nx_prt(sid, b["files"]["prt"].rsplit("/", 1)[1])) for b in (first, second)]
        plain, edited = fakes; texts = [n.t for n in edited.notes]
        self.assertEqual([m["check"] for m in made], [False, False], made)
        self.assertIn("DRILL << 6", texts); self.assertNotIn("METRIC MOLD DESIGN", texts); self.assertIn("METRIC MOLD DESIGN", [n.t for n in plain.notes]); self.assertIn("0.123", texts); self.assertIn("SEE 3D", texts)   # edited before the dimension was measured
        self.assertGreater(len(edited.lines), len(plain.lines)); self.assertTrue(any("53.85" in t for t in texts), texts)   # the measured distance
        spot = lambda f, t: next(((ul[0] + L / 2, ul[1] - H / 2) for n in f.notes if n.t == t for ul, L, H in [n.box]))
        a, b = spot(plain, "COMPUTER GRAPHICS"), spot(edited, "COMPUTER GRAPHICS"); self.assertAlmostEqual(b[0] - a[0], -30, 3); self.assertAlmostEqual(b[1] - a[1], 12, 3)
        # each note is as wide as, and centred on, the text of the app's sheet, turned ones too; the view sits on the sheet's corner
        sheet = json.loads((app.ROOT / sid / (second["files"]["prt"].rsplit("/", 1)[1] + ".json")).read_text(encoding="utf-8")); self.assertEqual(len(sheet["texts"]), len(edited.notes))
        self.assertIn(90, [t["r"] for t in sheet["texts"]])
        for t, n in zip(sheet["texts"], edited.notes):
            (x, y, _), L, H = n.box; r = math.radians(t["r"]); c, s = math.cos(r), math.sin(r); cap = t["h"] * .72
            self.assertAlmostEqual(L, t["w"], 2)
            self.assertAlmostEqual(x + L / 2 * c + H / 2 * s, t["x"] + t["w"] / 2 * c - cap / 2 * s, 3); self.assertAlmostEqual(y + L / 2 * s - H / 2 * c, t["y"] + t["w"] / 2 * s + cap / 2 * c, 3)
        self.assertEqual(edited.offset, [-8, 5])
        r = app.nx_prt(sid, second["files"]["prt"].rsplit("/", 1)[1]); self.assertTrue(r.filename.endswith("_dwg.prt")); self.assertEqual(Path(r.path).read_bytes(), b"nx")
        z = zipfile.ZipFile(io.BytesIO(app.nx_package(sid, second["files"]["prt"].rsplit("/", 1)[1]).body)); self.assertEqual(sorted(z.namelist()), ["MAKE_DRAWING.cmd", "nx_sheet.py", "sheet.json"])

    def test_painted_faces_get_their_colours_tolerance(self):
        """A colour put on a face in 3D reaches the sheet and its colour table; taking it off, or a deleted colour, gives the file's back."""
        import worker
        from test_features import box
        b = box(); m = cad.from_parts([("a", _brep(b), [78] * 6)]); worker.MODELS["t"] = m; c = m["comps"][0]
        def rows(**o):
            with tempfile.TemporaryDirectory() as d: return worker.build("t", 0, "PROTO", o, d, "x", *app.palette())[1]
        plain = rows(); self.assertFalse(any("GREEN" in r for r in plain))
        self.assertTrue(any("GREEN" in r for r in rows(paint={0: "green"}))); self.assertEqual([k for _, k in c["faces"]], ["green"] + ["orange"] * 5)
        cad.reclassify(m); self.assertEqual(c["faces"][0][1], "green")   # a colour-table change keeps the paint
        self.assertEqual(rows(paint={0: "gone", 99: "green"}), plain); self.assertEqual(rows(), plain); del worker.MODELS["t"]
        v = cad.describe(m)[0]; self.assertEqual(len(v["nodes"]), 6); self.assertEqual(sum(v["nodes"]) * 16, len(v["pos"]))   # 12 bytes a vertex, in base64
        self.assertEqual(app.DrawingRequest.model_validate_json('{"sid":"0123456789","comp":0,"mode":"CT","paint":{"3":"blue"}}').paint, {3: "blue"})

    def test_a_level_takes_its_own_faces_colour_only(self):
        """General drawing: a tight colour on an outer face does not set the tolerance of the other levels (steps, overall size)."""
        from test_features import box, cut
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.gp import gp_Pnt
        from OCP.TopAbs import TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer
        step = cut(box(), BRepPrimAPI_MakeBox(gp_Pnt(-1, -1, 12), gp_Pnt(15, 99, 99)).Shape())   # floor at z = 12, wall at x = 15
        solid = TopExp_Explorer(step, TopAbs_SOLID).Current(); c = cad.from_parts([("a", _brep(solid), [109] * 8)])["comps"][0]
        def at(z):   # index of the face at height z
            return next(i for i, x in enumerate(drawing.plane_faces(c)) if x and abs(x[0][2]) > .99 and abs(x[1][2] - z) < 1e-6)
        def tols(on):
            cad.paint(c, on); sh, _ = drawing.build(c, "PROTO", repeats=False); it = sh.items
            return [x[3] for x in it if x[0] == "T"]
        bottom, floor = at(0), at(12)
        t = tols({bottom: "green"}); self.assertIn("12.0", t); self.assertNotIn("12.000", " ".join(t))   # the outer face's colour stays on it
        a = tols({bottom: "green", floor: "orange"}); b = tols({bottom: "green", floor: "cyan"})
        self.assertTrue(any(x.startswith("12.000") and "0.02" in x for x in a), a); self.assertEqual([x for x in a if x.startswith("12.0")], [x for x in b if x.startswith("12.0")])
        old = PALETTE["orange"]; PALETTE["orange"] = dict(old, PROTO=("pm", .033))
        try: n = tols({bottom: "green", floor: "orange"})
        finally: PALETTE["orange"] = old
        self.assertTrue(any(x.startswith("12.000") and "0.033" in x for x in n), n)

    def test_a_painted_face_wins_over_the_faces_it_is_flush_with(self):
        """Two floors on one level, both fitting area: painting one gives the size its colour, looser or not functional, in both drawing types."""
        from test_features import box, cut
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.TopAbs import TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer
        from OCP.gp import gp_Pnt
        import reference
        s = box()
        for a, b in ((-1, 10), (28, 99)): s = cut(s, BRepPrimAPI_MakeBox(gp_Pnt(a, -1, 12), gp_Pnt(b, 99, 99)).Shape())
        c = cad.from_parts([("a", _brep(TopExp_Explorer(s, TopAbs_SOLID).Current()), [129] * 10)])["comps"][0]
        floors = [i for i, x in enumerate(drawing.plane_faces(c)) if x and abs(x[0][2]) > .99 and abs(x[1][2] - 12) < 1e-6]; self.assertEqual(len(floors), 2)
        def printed(on):
            cad.paint(c, on); it = drawing.build(c, "PROTO", repeats=False)[0].items
            return [" ".join(x[3] for x in it[i:i + 3] if x[0] == "T") for i in range(len(it)) if it[i][0] == "T" and it[i][3].startswith("12.0")], {k for k, _ in reference.touched(c, dict(x=[0, 1, 0], y=[0, 0, 1]), [15, 12], 1)}
        none, codes = printed({}); self.assertIn("0.005", none[0]); self.assertEqual(codes, {"medium_steel"})
        for f in floors:
            t, codes = printed({f: "orange"}); self.assertTrue(t and all("0.02" in x for x in t), t); self.assertEqual(codes, {"orange"})
        t, codes = printed({floors[0]: "medium_pink"}); self.assertEqual(t, ["12.0"]); self.assertEqual(codes, {"medium_pink"})
        t, codes = printed({floors[0]: "orange", floors[1]: "green"}); self.assertIn("0.01", t[0]); self.assertEqual(codes, {"orange", "green"})   # both painted: the tighter
        self.assertEqual(printed({floors[0]: "gone"}), (none, {"medium_steel"}))

    def test_repeats_hidden_lose_no_measurement(self):
        """Every (axis, label, tolerance) of the full sheet is still there, once; 0.000 stays only beside levels measured from it."""
        import re
        from collections import Counter
        from OCP.TopAbs import TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer
        from test_features import box, cut, cyl
        body = TopExp_Explorer(cut(box(), cyl(20, 15, -1, 3, 22), cyl(0, 15, 12, 8, 9), cyl(40, 15, 5, 6, 20)), TopAbs_SOLID).Current()
        c = cad.from_parts([("a", _brep(body), [78] * 40)])["comps"][0]
        def labels(**o):
            sh, _ = drawing.build(c, "PROTO", **o); g = {}
            for n, t in sh.tags.items():
                if t.get("k") == "ordinate": g.setdefault(sh.groups[n], [t["a"]]).append(re.sub(r" \(\d+x\)$", "", sh.items[n][3]))
            return Counter(tuple(x) for x in g.values()), [it[3] for it in sh.items if it[0] == "T"]
        (full, ft), (once, ot) = labels(), labels(repeats=False)
        self.assertGreater(sum(full.values()), sum(once.values())); self.assertEqual(set(full), set(once))
        self.assertEqual([k for k, n in once.items() if n > 1 and k[1] != "0.000"], []); self.assertIn(drawing.ONCE_NOTE, ot); self.assertNotIn(drawing.ONCE_NOTE, ft)

    def test_dashes_run_on_over_vertices(self):
        self.assertEqual(drawing.dashes([(0, 0), (3, 0), (10, 0)], (4, 2)), [[(0, 0), (3, 0), (4, 0)], [(6, 0), (10, 0)]])
        self.assertEqual(drawing.dashes([(0, 0), (1, 0)], (4, 2)), [[(0, 0), (1, 0)]])

    def test_nx_failures_are_reported(self):
        sheet = dict(w=914.4, h=609.6, probe=5.56, lines={"BORDER": [[(0, 0), (9, 0)]]}, texts=[])
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, "s.json"); src.write_text(json.dumps(sheet)); f = FakeNX(); f.module.Session.GetSession.return_value.DisplayManager.NewDisplayModification.side_effect = RuntimeError("no style")
            def go(name, fake): return nxpackage.draw(src, "a", Path(d, name))
            with mock.patch.object(nxpackage, "_run", lambda fo, s, o, m: (fo / "nx.log").write_text(f.run(s, o))):
                out, report, check = go("1", f); self.assertTrue(check); self.assertIn("no style", report)   # looks only: the drawing is there
                f.part.DrawingSheets.DrawingSheetBuilder = mock.Mock(side_effect=RuntimeError("no sheet"))
                with self.assertRaises(ValueError) as cm: go("2", f)
            self.assertIn("no sheet", str(cm.exception)); self.assertEqual(list(Path(d, "2").glob("*.prt")), [])   # no half-made file
        with mock.patch.object(nxpackage, "runner", return_value=None), self.assertRaises(HTTPException) as cm: asyncio.run(app.make_nx_prt("0" * 10, "../x"))
        self.assertEqual(cm.exception.status_code, 404)


    def test_a_linked_drawing_comes_with_its_3d_part(self):
        """NX gets the uploaded part when the sheet has views to put it in, and drawing and part leave together; else the drawing alone."""
        got = []
        def run(folder, sheet, out, model): got.append(model); out.write_bytes(b"nx"); (folder / "nx.log").write_text("[1/1] OK x")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(nxpackage, "_run", run):
            part = Path(d, "a b.prt"); part.write_bytes(b"3d"); s = Path(d, "s.json"); names = lambda b: sorted(zipfile.ZipFile(b).namelist())
            s.write_text(json.dumps(dict(views=[1]))); out, _, check = nxpackage.draw(s, "a b", Path(d, "1"), str(part)); self.assertFalse(check)
            self.assertEqual(out.name, "a b_dwg.zip"); self.assertEqual(names(out), ["a b.prt", "a b_dwg.prt"]); self.assertEqual(Path(got[0]).parent, Path(d, "1"))
            z = io.BytesIO(nxpackage.build(s, "a b", str(part))); self.assertIn("a b.prt", names(z)); self.assertIn(b'"%~dp0a b.prt"', zipfile.ZipFile(z).read("MAKE_DRAWING.cmd"))
            s.write_text("{}"); out, *_ = nxpackage.draw(s, "a b", Path(d, "2"), str(part)); self.assertEqual((out.name, got[1]), ("a b_dwg.prt", None))
            z = zipfile.ZipFile(io.BytesIO(nxpackage.build(s, "a b", str(part)))); self.assertNotIn("a b.prt", z.namelist()); self.assertNotIn(b"MODEL", z.read("MAKE_DRAWING.cmd"))


class ReaderTests(unittest.TestCase):
    def test_colour_table(self):
        """Counts and colours are packed numbers (one byte up to 126, then two); the flags after them end a true table."""
        for n in (3, 130):
            key = nxprt._pack(n); want = ([78, 129, 171] * n)[:n]
            b = b"junk" + key + b"\0\0\0\x01" + key + b"".join(map(nxprt._pack, want)) + b"\x01" + key + b"\x01" * n
            self.assertEqual(nxprt.colour_tables(b, [n, 5]), {n: [want]})
            self.assertEqual(nxprt.colour_tables(b[:-n - 1 - len(key)] + b"xxxx", [n]), {})

    def test_directory(self):
        name = b"/Root/A"; head = b"SPLMSSTR" + bytes(20); at = len(head) + 4 + len(name) + 16
        self.assertEqual(nxprt.sections(head + struct.pack("<I", 7) + name + struct.pack("<QQ", at, 3) + b"abc"), {"/Root/A": (at, 3)})

    def test_nx_number_is_matched_exactly(self):
        self.assertEqual([classify(p["nx"]) for p in PALETTE.values()], list(PALETTE)); self.assertIsNone(classify(217))   # NX colours end at 216

    def test_not_an_nx_part_is_a_clear_error(self):
        for name, data, text in (("a.prt", b"creo part", "not a Siemens NX part"), ("a.zip", b"x", "damaged"), ("a.zip", zipped(b=b"x"), "not a Siemens NX part")):
            up = _FakeUpload(data); up.filename = name
            with self.assertRaises(ValueError) as cm: prt.load(name, data)
            self.assertIn(text, str(cm.exception))
        with self.assertRaises(HTTPException) as cm: asyncio.run(app.upload(up))
        self.assertEqual(cm.exception.status_code, 400)

    def tearDown(self):
        for p in app.POOLS.values(): p.shutdown()
        app.POOLS.clear()


@unittest.skipUnless(os.environ.get("PRT_SAMPLES"), "PRT_SAMPLES is not set")
class SampleTests(unittest.TestCase):
    def test_samples(self):
        for f in sorted(Path(os.environ["PRT_SAMPLES"]).glob("*.prt")):
            if f.stem.endswith("_dwg"): continue   # a drawing holds no solid
            with self.subTest(f.name):
                comps, _ = prt.load(f.name, f.read_bytes()); c = comps[0]
                self.assertEqual(len(c["rgb"]), len(cad.faces_of(c["solid"]))); self.assertNotIn(None, c["rgb"])
                self.assertTrue(prt.BRepCheck_Analyzer(c["solid"]).IsValid())


if __name__ == "__main__": unittest.main()
