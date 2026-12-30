import json, os, sys, traceback, glob, time
import NXOpen, NXOpen.UF, NXOpen.Drawings
S = NXOpen.Session.GetSession(); UF = NXOpen.UF.UFSession.GetUFSession()
def T(f):
    try: return f()
    except Exception as e: return "ERR " + str(e)[:100]
def P(p): return [round(p.X,6), round(p.Y,6), round(p.Z,6)]
def tree(c, out, d=0):
    p, m = c.GetPosition()
    out.append(dict(name=c.DisplayName, d=d, sup=T(lambda: c.IsSuppressed), t=P(p), m=[m.Xx,m.Xy,m.Xz,m.Yx,m.Yy,m.Yz,m.Zx,m.Zy,m.Zz]))
    for k in c.GetChildren(): tree(k, out, d+1)
def plain(x):
    if isinstance(x, (str,int,float,bool)) or x is None: return x
    if isinstance(x, (list,tuple)): return [plain(i) for i in x]
    if hasattr(x,'X'): return P(x)
    return str(x)
def main(src, out):
    t = time.time(); S.Parts.OpenBaseDisplay(src); part = S.Parts.Work
    r = dict(file=os.path.basename(src), comps=[], sec=[], det=[], box=[], labels=[])
    for d in part.Dimensions: r["box"].append(dict(b=plain(T(lambda: UF.Drf.AskAnnotationTextBox(d.Tag))), ang=T(lambda: d.GetDimensionPreferences().OrientationIsHorizontal if False else None), tol=str(T(lambda: d.ToleranceType))))
    for n in part.Labels:
        def lead():
            b = part.Annotations.CreateDraftingNoteBuilder(n)
            try:
                o = []
                for i in range(b.Leader.Leaders.Length):
                    q, v, pt = b.Leader.Leaders.FindItem(i).Leader.GetValue(); o.append([type(q).__name__, v.Name if v else None, P(pt)])
                return o
            finally: b.Destroy()
        r["labels"].append(dict(t=list(n.GetText()), lead=T(lead)))
    root = part.ComponentAssembly.RootComponent
    if root: T(lambda: tree(root, r["comps"]))
    for sh in part.DrawingSheets:
        T(sh.Open)
        for v in sh.GetDraftingViews():
            if isinstance(v, NXOpen.Drawings.SectionView):
                e = dict(view=v.Name, dir=[a for a in dir(v) if 'ection' in a or 'Line' in a])
                sl = T(lambda: UF.Draw.AskSxlineOfSxview(v.Tag)); e["sxline"] = plain(sl)
                if not isinstance(sl, str):
                    tag = sl[0] if isinstance(sl, (list,tuple)) else sl
                    e["simple"] = plain(T(lambda: UF.Draw.AskSimpleSxline(tag)))
                    e["segs"] = plain(T(lambda: UF.Draw.AskSxlineSxsegs(tag, NXOpen.UF.Draw.SxsegType.SxsegUnknown)))
                    o = T(lambda: NXOpen.TaggedObjectManager.GetTaggedObject(tag)); e["cls"] = type(o).__name__; e["clsdir"] = [a for a in dir(o) if a[0].isupper()][:120]
                r["sec"].append(e)
            if isinstance(v, NXOpen.Drawings.DetailView): r["det"].append(dict(view=v.Name, b=plain(T(lambda: UF.Draw.AskViewBorders(v.Tag))), bound=plain(T(lambda: UF.Draw.AskBoundaryCurves(v.Tag, 1))), par=plain(T(lambda: v.GetParentView().Name))))
    json.dump(r, open(os.path.join(out, r["file"] + ".2.json"), "w"), indent=0); print(r["file"], round(time.time()-t,1), flush=True)
    S.Parts.CloseAll(NXOpen.BasePart.CloseModified.CloseModified, None)
for f in sorted(glob.glob(os.path.join(sys.argv[1], "*_dwg.prt"))):
    try: main(f, sys.argv[2])
    except Exception: print("FAIL", f); traceback.print_exc(); sys.stdout.flush()
