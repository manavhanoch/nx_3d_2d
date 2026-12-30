"""The measurements the reference drawings show, each once. PRT_SAMPLES: the folder with the nine reference parts tests them for real."""
import copy, os, re, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
import app, cad, drawing, reference as R, worker
from test_prt import _brep
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform


def step(length=30.0, at=12.0, mirror=False):
    """A 20 x 10 block with a step at x = `at`, 4 deep."""
    s = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(length, 20.0, 10.0).Shape(), BRepPrimAPI_MakeBox(gp_Pnt(at, -1, 6), 100.0, 30.0, 10.0).Shape()).Shape()
    if mirror: t = gp_Trsf(); t.SetMirror(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0))); s = BRepBuilderAPI_Transform(s, t, True).Shape()
    ex = TopExp_Explorer(s, TopAbs_SOLID); s = ex.Current()
    return cad.from_parts([("a", _brep(s), [78] * len(cad.faces_of(s)))])["comps"][0]


def dim(k, a, b, val, at, v=0, ax=0, **o): return dict(v=v, k=k, p=[a, b], val=val, dec=2, at=at, rot=0, ax=ax, **o)

VIEW = lambda x, y, o, box: dict(kind="main", x=x, y=y, s=5.0, o=o, box=box)
REF = dict(name="block", faces=8, lo=[0, 0, 0], hi=[30, 20, 10], labels=[dict(t=["PART AREA"], at=[400, 400], leads=[[0, 5, 10]])],
           views=[VIEW([1, 0, 0], [0, 0, 1], [100, 300], [100, 300, 250, 350]), VIEW([1, 0, 0], [0, 1, 0], [100, 400], [100, 400, 250, 500])],
           dims=[dim("ord", [0, 0], [0, 0], 0.0, [100, 280]), dim("ord", [0, 0], [12, 6], 12.0, [160, 370]), dim("lin", [12, 6], [12, 10], 4.0, [170, 335], ax=1, tol=[0, -.01]),
                 dim("lin", [0, 0], [30, 0], 30.0, [175, 270]),
                 dim("ord", [0, 0], [12, 0], 12.0, [160, 390], v=1), dim("lin", [0, 0], [0, 20], 20.0, [80, 450], v=1, ax=1)])


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(R, "REFS", [copy.deepcopy(REF)]); p.start(); self.addCleanup(p.stop)

    def shown(self, c):
        r, dims, *_ = R.match(c); return [(R.label(d), d["v"]) for d in R.once(r, dims)]

    def test_only_the_reference_measurements_each_once(self):
        c = step(); self.assertTrue(R.match(c)[3])
        self.assertEqual(self.shown(c), [("0.00", 0), ("12.00", 0), ("4.00", 0), ("30.00", 0), ("20.00", 1)])   # 12.00 is in both views: shown in the first
        sh, _ = R.build(c, "PROTO"); values = re.findall(r">(\d+\.\d\d)<", sh.svg())
        self.assertEqual(sorted(values), ["0.00", "12.00", "20.00", "30.00", "4.00"])

    def test_values_are_measured_on_the_part_never_copied(self):
        c = step(length=33.0, at=12.3); m = R.match(c); self.assertFalse(m[3])
        self.assertEqual([t for t, _ in self.shown(c)], ["0.00", "12.30", "4.00", "33.00", "20.00"])
        with mock.patch.object(R, "FIT", .4): gone = self.shown(step(at=16.0))   # moved too far to be the same place: left out, not printed as 12
        self.assertNotIn("12.00", [t for t, _ in gone])

    def test_tolerances_come_from_the_colour_table(self):
        """The colour of the faces a size ends on gives its tolerance; another value in the table gives another one; the looser end counts."""
        c = step(); f = R._walls(c); X = np.array([1, 0, 0]); face = lambda s, x: next(i for i, w in enumerate(f) if w[0] @ X == s and abs(w[1][0] - x) < 1e-6)
        def tol(label, **colours):
            c["faces"] = [(a, colours.get({face(-1, 0): "left", face(1, 12): "step", face(1, 30): "right"}.get(i), None)) for i, (a, _) in enumerate(c["faces"])]
            r, dims, *_ = R.match(c); return next(R.limit(c, r, d, "PROTO") for d in dims if R.label(d) == label)
        rule = lambda kind, v: dict(R.PALETTE["orange"], PROTO=(kind, v))
        with mock.patch.dict(R.PALETTE, a=rule("pm", .03), b=rule("sr", .004), n=rule("pm", .1), q=rule("ref", 0)), mock.patch.object(R, "FUNCTIONAL", {"a", "b", "q"}):
            self.assertEqual(tol("12.00", step="a"), [.03, -.03]); self.assertEqual(tol("12.00", step="b"), [0, -.004])   # steel taken off that face makes it shorter
            self.assertEqual(tol("30.00", left="b", right="a"), [.03, -.03]); self.assertEqual(tol("30.00", left="b", right="b"), [0, -.004])
            self.assertIsNone(tol("30.00", left="b", right="n")); self.assertIsNone(tol("12.00", step="n")); self.assertIsNone(tol("12.00", step="q"))
            self.assertEqual(tol("4.00"), [0, -.01])   # no colour there: the reference's own
            R.PALETTE["b"] = rule("sr", .0125); self.assertEqual(tol("12.00", step="b"), [0, -.0125])
            sh, _ = R.build(c, "PROTO"); self.assertIn(">-0.0125<", sh.svg()); self.assertIn(">12.000<", sh.svg())

    def test_hand_edits_stay_on_their_text_when_a_tolerance_appears(self):
        c = step(); n = lambda: [t[3] for t in (lambda s: [s.items[i] for i in s.numbered()])(R.build(c, "PROTO")[0])]
        a = n(); c["faces"] = [(f, None) for f, _ in c["faces"]]; b = n(); self.assertIn("+0.02", a); self.assertNotIn("+0.02", b)
        for t in ("12.00", "4.00", "30.00", "20.00", "PART AREA"): self.assertEqual(a.index(t), b.index(t), t)

    def test_nx_gets_views_and_dimensions(self):
        """Every measurement goes to NX as data and as a drawing of itself; a moved label moves the dimension, a changed one stays a text."""
        sh, _ = R.build(step(), "PROTO"); d = sh.nx(); self.assertEqual([x["label"] for x in d["dims"]], ["0.00", "12.00", "4.00", "30.00", "20.00"])
        self.assertEqual([v["kind"] for v in d["views"]], ["main", "main"]); self.assertTrue(all(v["lines"] for v in d["views"])); self.assertTrue(all(x["real"] for x in d["dims"]))
        self.assertEqual((d["dims"][1]["number"], d["dims"][1]["tol"], d["dims"][1]["q"][1][0]), ("12.00", [.02, -.02], 12.0)); self.assertNotIn("12.00", [t["t"] for t in d["texts"]])
        at = {t: i for i, n in enumerate(sh.numbered()) for t in [sh.items[n][3]]}
        sh.edit([dict(i=at["12.00"], was="12.00", text=None, dx=5, dy=-3), dict(i=at["30.00"], was="30.00", text="31", dx=0, dy=0)]); e = sh.nx()["dims"]
        self.assertEqual([round(b - a, 6) for a, b in zip(d["dims"][1]["at"], e[1]["at"])], [5, -3]); self.assertTrue(e[1]["real"]); self.assertFalse(e[3]["real"]); self.assertIn("31", [t["t"] for t in e[3]["texts"]])

    def test_a_mirrored_part_fits(self):
        self.assertEqual(sorted(t for t, _ in self.shown(step(mirror=True))), ["0.00", "12.00", "20.00", "30.00", "4.00"])

    def test_two_different_tolerances_on_one_level_both_stay(self):
        r = copy.deepcopy(REF); r["dims"][1]["tol"] = [.01, 0]; r["dims"][4]["tol"] = [0, -.01]
        with mock.patch.object(R, "REFS", [r]): self.assertEqual([t for t, _ in self.shown(step())].count("12.00"), 2)

    def test_a_part_that_fits_none_gets_the_general_drawing_without_repeats(self):
        s = BRepPrimAPI_MakeBox(3.0, 40.0, 7.0).Shape(); m = cad.from_parts([("a", _brep(s), [78] * 6)]); worker.MODELS["r"] = m
        try:
            self.assertIsNone(R.match(m["comps"][0]))
            with tempfile.TemporaryDirectory() as d, mock.patch.object(drawing, "build", wraps=drawing.build) as b:
                got = worker.build("r", 0, "PROTO", dict(reference=True), d, "x", *app.palette()); self.assertIsNone(got[3]); self.assertIs(b.call_args.kwargs["repeats"], False)
        finally: del worker.MODELS["r"]

    def test_worker_uses_the_reference_unless_told_otherwise(self):
        worker.MODELS["r"] = {"comps": [step()]}
        try:
            with tempfile.TemporaryDirectory() as d:
                run = lambda **o: worker.build("r", 0, "PROTO", o, d, "x", *app.palette())[3]
                self.assertEqual(run(reference=True), "block"); self.assertIsNone(run(reference=False)); self.assertIsNone(run(reference=True, orient="x"))
        finally: del worker.MODELS["r"]

    def test_general_drawing_calls_out_a_chamfer_size_once(self):
        s = drawing.Sheet(); s.once = set(); g = {("R0.50", ("none", 0), ""): [(10, 10)]}
        drawing.callouts(s, g, 50); n = len(s.items); drawing.callouts(s, {("R0.50 (TYP)", ("none", 0), ""): [(90, 90)]}, 50, once=True); self.assertEqual(len(s.items), n)


@unittest.skipUnless(os.environ.get("PRT_SAMPLES"), "PRT_SAMPLES is not set")
class RealTests(unittest.TestCase):
    """Every reference part gets every measurement of its own drawing, with the printed value."""

def _real(ref):
    def test(self):
        f = Path(os.environ["PRT_SAMPLES"]) / f"{ref['name']}.prt"
        if not f.is_file(): self.skipTest(f"{f.name} is not in PRT_SAMPLES")
        c = cad.from_parts(cad.load_parts(str(f), dict(app.palette()[0]))[1])["comps"][0]; r, dims, share, same = R.match(c)
        self.assertEqual((r["name"], share, same), (ref["name"], 1, True)); self.assertEqual([R.label(d) for d in dims], [R.label(d) for d in ref["dims"]])
        on = R.once(r, dims)
        for d in dims: self.assertTrue(any(e["k"] in ("ord", "lin") and d["k"] in ("ord", "lin") or e["k"] == d["k"] for e in on if abs(e["val"] - d["val"]) < R.SAME or R.label(e) == R.label(d)), R.label(d))   # left out only when it is shown already
    return test

for _r in R.REFS: setattr(RealTests, "test_" + _r["name"].split("-")[-2], _real(_r))

if __name__ == "__main__": unittest.main()
