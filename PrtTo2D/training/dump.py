import json, os, sys, traceback, glob
import NXOpen, NXOpen.UF, NXOpen.Annotations, NXOpen.Drawings
S = NXOpen.Session.GetSession(); UF = NXOpen.UF.UFSession.GetUFSession()
def T(f, d=None):
    try: return f()
    except Exception as e: return d if d is not None else "ERR " + str(e)[:80]
def P(p): return [round(p.X,4), round(p.Y,4), round(p.Z,4)]
def assoc(d):
    out = []
    for i in range(1, 4):
        try: a = d.GetAssociativity(i)
        except Exception: break
        try:
            o = a.FirstObject
            out.append(dict(obj=type(o).__name__, pt=P(a.PickPoint), opt=str(a.PointOption), view=T(lambda: a.ObjectView.Name)))
        except Exception as e: out.append(dict(err=str(e)[:80]))
    return out
def main(src, out):
    S.Parts.LoadOptions.ComponentsToLoad = NXOpen.LoadOptions.LoadComponents.All
    S.Parts.LoadOptions.LoadLatest = False
    S.Parts.LoadOptions.ComponentLoadMethod = NXOpen.LoadOptions.LoadMethod.FromDirectory
    S.Parts.LoadOptions.UsePartialLoading = False
    r = S.Parts.OpenBaseDisplay(src); part = r[0] if isinstance(r, tuple) else r
    part = S.Parts.Work
    res = dict(file=os.path.basename(src), sheets=[], dims=[], notes=[], labels=[], other={})
    for sh in part.DrawingSheets:
        T(lambda: sh.Open())
        vs = []
        for v in sh.GetDraftingViews():
            m = T(lambda: v.Matrix)
            vs.append(dict(name=v.Name, type=type(v).__name__, scale=T(lambda: v.Style.General.Scale), ref=T(lambda: P(v.GetDrawingReferencePoint())),
              m=T(lambda: [m.Xx,m.Xy,m.Xz,m.Yx,m.Yy,m.Yz]), o=T(lambda: list(UF.View.MapModelToDrawing(v.Tag,[0.,0.,0.]))),
              b=T(lambda: list(UF.Draw.AskViewBorders(v.Tag)))))
        res["sheets"].append(dict(name=sh.Name, w=sh.Length, h=sh.Height, views=vs))
    for d in part.Dimensions:
        e = dict(type=type(d).__name__, size=T(lambda: d.ComputedSize), text=T(lambda: [list(x) for x in d.GetDimensionText()]),
            tol=T(lambda: str(d.ToleranceType)), up=T(lambda: d.UpperMetricToleranceValue), lo=T(lambda: d.LowerMetricToleranceValue), at=T(lambda: P(d.AnnotationOrigin)),
            prec=T(lambda: d.NominalDecimalPlaces), layer=T(lambda: d.Layer), blank=T(lambda: d.IsBlanked), ret=T(lambda: d.IsRetained), assoc=assoc(d),
            views=T(lambda: [v.Name for v in d.GetViews()] if hasattr(d,'GetViews') else []))
        def app():
            a = d.GetAppendedText(); return dict(b=list(a.GetBeforeText()), a=list(a.GetAfterText()), u=list(a.GetAboveText()), l=list(a.GetBelowText()))
        e["app"] = T(app); res["dims"].append(e)
    for n in part.Notes: res["notes"].append(dict(t=T(lambda: list(n.GetText())), at=T(lambda: P(n.AnnotationOrigin))))
    for n in part.Labels: res["labels"].append(dict(t=T(lambda: list(n.GetText())), at=T(lambda: P(n.AnnotationOrigin))))
    json.dump(res, open(os.path.join(out, res["file"] + ".json"), "w"), indent=0)
    print(res["file"], len(res["dims"]), "dims", len(res["notes"]), len(res["labels"]), flush=True)
    try:
        b = part.PlotManager.CreatePrintPdfbuilder()
        b.SourceBuilder.SetSheets(list(part.DrawingSheets)); b.Filename = os.path.join(out, res["file"] + ".pdf"); b.Append = False
        b.Colors = NXOpen.PrintPDFBuilder.Color.BlackOnWhite
        b.Commit(); b.Destroy()
    except Exception as e: print("pdf", e, flush=True)
    S.Parts.CloseAll(NXOpen.BasePart.CloseModified.CloseModified, None)
for f in sorted(glob.glob(os.path.join(sys.argv[1], "*_dwg.prt"))):
    if len(sys.argv) > 3 and sys.argv[3] not in f: continue
    try: main(f, sys.argv[2])
    except Exception: print("FAIL", f); traceback.print_exc(); sys.stdout.flush()
