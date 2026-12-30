"""The geometry process (app.run_in("geo", ...)): holds every loaded model and runs all OpenCascade work on them.
OCP keeps the GIL, so in the server process a build froze every request (an 80 s build stalled it for up to 6 s
at a time). One process runs one task at a time, in the order sent, so no lock is needed here.
The server sends its colour table with each call: a change there re-matches the faces here (cad.reclassify)."""
import ocpcompat  # noqa
from pathlib import Path
import json
import cad, drawing, reference, tolerances

MODELS = {}   # sid -> model from cad.from_parts
SEEN = None   # the (palette, functional) the faces were last matched with

def _sync(palette, functional):
    global SEEN
    if SEEN == (palette, functional): return
    tolerances.PALETTE.clear(); tolerances.PALETTE.update(palette)
    tolerances.FUNCTIONAL.clear(); tolerances.FUNCTIONAL.update(functional)
    for m in MODELS.values(): cad.reclassify(m)
    SEEN = (palette, functional)

class UnknownModel(LookupError):
    """The model is not here (dropped by a newer upload, or never loaded): app.run_in answers 404."""

def _model(sid):
    if sid not in MODELS: raise UnknownModel(sid)
    return MODELS[sid]

def _rows(m): return [{"name": c["name"], "colours": sorted({x for _, x in c["faces"] if x})} for c in m["comps"]]

def add(sid, parts, palette, functional):
    """Keep a model read by cad.load_parts. Returns its part rows (name, colours)."""
    _sync(palette, functional); MODELS[sid] = cad.from_parts(parts); return _rows(MODELS[sid])

def forget(sid): MODELS.pop(sid, None)

def parts(sid, palette, functional):
    """Part rows with the colours as the current table matches them. UnknownModel for an unknown model."""
    _sync(palette, functional); return _rows(_model(sid))

def build(sid, comp, mode, opts, folder, stem, palette, functional):
    """Build one sheet and write folder/stem.svg, .dxf, .json (for NX) and .pdf. Returns (svg, legend, pdf error or None,
    name of the reference drawing that chose the measurements or None).
    opts["reference"]: show what the reference drawings show. A part that fits none of them, or a turned view or another datum, gets
    drawing.build() without repeats."""
    _sync(palette, functional)
    opts = dict(opts); edits = opts.pop("text_edits", []); marks = opts.pop("gdt", []); c = _model(sid)["comps"][comp]; cad.paint(c, opts.pop("paint", {}))
    opts["custom_dims"] = [dict(d, a=cad.to_part(c, d["a"]), b=cad.to_part(c, d["b"])) for d in opts.get("custom_dims", ())]   # viewer points
    got = None
    if opts.pop("reference", False):
        if opts.get("orient", "auto") == "auto" and opts.get("datum", "model") in ("model", "corner"):
            got = reference.build(c, mode, **{k: v for k, v in opts.items() if k not in ("orient", "datum", "repeats")})
        opts["repeats"] = False
    sheet, legend = got or drawing.build(c, mode, **opts); sheet.edit(edits); drawing.gdt(sheet, marks)
    p = Path(folder) / stem; svg = sheet.svg()
    p.with_suffix(".svg").write_text(svg, encoding="utf-8"); sheet.dxf(str(p.with_suffix(".dxf")))
    p.with_suffix(".json").write_text(json.dumps(sheet.nx()), encoding="utf-8")   # for nx_sheet.py
    try: sheet.pdf(str(p.with_suffix(".pdf"))); err = None
    except Exception as e: err = f"PDF failed: {e!r}"; print(err)
    return svg, legend, err, reference.match(c)[0]["name"] if got else None

def datum_pick(sid, comp, point, orient):
    c = _model(sid)["comps"][comp]; return drawing.datum_pick(c, cad.to_part(c, point), orient)
