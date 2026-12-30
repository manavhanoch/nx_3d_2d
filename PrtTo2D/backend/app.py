import asyncio, atexit, math, multiprocessing, os, re, shutil, uuid, tempfile, hashlib, json, threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from fastapi.middleware.gzip import GZipMiddleware
from pathlib import Path
from fastapi import FastAPI, UploadFile, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
import cad, drawing, nxpackage, prt, sheetdata, tolerances, worker, xlsx

app = FastAPI(title="Drawing Studio")
app.add_middleware(GZipMiddleware, minimum_size=1000)
SESS, BYHASH, ROOT = {}, {}, Path(tempfile.mkdtemp(prefix="dstudio_"))
# SESS: sid -> {file_name, names, model: the uploaded NX part or None, nx: drawing file stem -> its finished NX drawing}; the models themselves live in the geometry process (worker.py).
DRAWINGS = {}      # (sid, comp, mode, options json) -> response body
BUILDING = {}      # same key -> the build running for it, so a second identical request waits on it
CACHE_MAX = 24
MAX_SESSIONS = 8   # older uploads are removed (data, files and drawings) when this is passed
MAX_UPLOAD_MB = int(os.environ.get("DSTUDIO_MAX_UPLOAD_MB", "200"))
MAX_SHEET_MB = 50   # a generated sheet is well under 5 MB
PALETTE_LOCK = threading.Lock()   # one colour-table change at a time (tolerances is not thread-safe)
PALETTE_GEN = [0]   # raised by every colour-table change: part of the drawing cache key, so a build started before a change is never served after it
atexit.register(lambda: shutil.rmtree(ROOT, ignore_errors=True))  # temp files go when the server stops
MODES = ("PROTO", "NCT", "CT")
ORIENTS = ("auto", "x", "y", "z", "auto180", "x180", "y180", "z180")   # 180 = the top view turned half a turn
SID_RE = re.compile(r"[0-9a-f]{10}")
FILE_RE = re.compile(r"drawing_\d+_(?:PROTO|NCT|CT)_[0-9a-f]{8}\.(?:svg|dxf|pdf)")

def drop(sid):
    """Forget one upload: its model, hash entry, cached drawings and folder."""
    SESS.pop(sid, None)
    if "geo" in POOLS: POOLS["geo"].submit(worker.forget, sid)
    for h in [h for h, v in BYHASH.items() if v[0] == sid]: BYHASH.pop(h, None)
    for k in [k for k in DRAWINGS if k[0] == sid]: DRAWINGS.pop(k, None)
    shutil.rmtree(ROOT / sid, ignore_errors=True)

def check_mode(v):
    """Query-parameter mode check for the GET route: case-insensitive, 422 on a typo."""
    v = (v or "").upper()
    if v not in MODES: raise HTTPException(422, f"mode must be one of {', '.join(MODES)}")
    return v

def check_orient(v):
    v = (v or "auto").lower()
    if v not in ORIENTS: raise HTTPException(422, f"orient must be one of {', '.join(ORIENTS)}")
    return v

def session(sid):
    if not SID_RE.fullmatch(sid) or sid not in SESS: raise HTTPException(404, "unknown model")
    SESS[sid] = SESS.pop(sid)   # keep it as the most recently used
    return SESS[sid]

def component(model, part):
    if not 0 <= part < len(model["names"]): raise HTTPException(404, "unknown component")
    return model["names"][part]

async def read_limited(file, limit_mb=None):
    """Read an upload in 1 MB chunks; HTTP 413 as soon as it passes the limit."""
    limit = (MAX_UPLOAD_MB if limit_mb is None else limit_mb) * 1024 * 1024
    buf = bytearray()
    while chunk := await file.read(1 << 20):
        buf += chunk
        if len(buf) > limit: raise HTTPException(413, f"File is larger than {limit // 1048576} MB")
    return bytes(buf)

# OCP keeps the GIL, so OpenCascade work in this process would freeze every request. It runs in two worker
# processes, one task at a time each: "load" reads STEP and NX files (cad.load_parts), "geo" holds the models and builds
# the sheets (worker.py), so an upload never waits on a build. A crash in either never takes the server down.
POOLS = {}
SPAWN = multiprocessing.get_context("spawn")   # Linux's default fork copies a server that has OCP loaded and its threads: the child can hang

def palette(): return dict(tolerances.PALETTE), set(tolerances.FUNCTIONAL)   # what the geometry process matches faces with

async def run_in(pool, fn, *args):
    if pool not in POOLS: POOLS[pool] = ProcessPoolExecutor(1, mp_context=SPAWN)
    try: return await asyncio.get_running_loop().run_in_executor(POOLS[pool], fn, *args)
    except BrokenProcessPool:
        POOLS.pop(pool, None)
        if pool == "load": raise HTTPException(400, "Could not read the model: the reader stopped on this file")
        for sid in list(SESS): drop(sid)   # the models went with the process: forget them and their files
        raise HTTPException(503, "The geometry process stopped; upload the file again")
    except worker.UnknownModel: raise HTTPException(404, "unknown model")   # dropped by a newer upload while this waited

atexit.register(lambda: [p.shutdown(wait=False, cancel_futures=True) for p in POOLS.values()])

@app.post("/api/upload")
async def upload(file: UploadFile):
    data = await read_limited(file); h = hashlib.sha1(data).hexdigest()
    if h in BYHASH and BYHASH[h][0] in SESS: return {"sid": BYHASH[h][0], "hash": h, "components": BYHASH[h][1], "warnings": BYHASH[h][2], "nx": nxpackage.runner() is not None}  # same file: instant
    sid = uuid.uuid4().hex[:10]; d = ROOT / sid; d.mkdir()
    name = file.filename or ""; native = prt.is_prt(name)
    try:
        # A .prt names its part by its file name, so that is kept (made safe); a STEP file carries its own names.
        src = d / (re.sub(r'[<>:"|?*\x00-\x1f]', "_", Path(name.replace("\\", "/")).name)[-150:] if native else "in.step"); src.write_bytes(data)
        comps, parts, warnings = await run_in("load", cad.load_parts, str(src), palette()[0])
        rows = await run_in("geo", worker.add, sid, parts, *palette())
    except HTTPException: shutil.rmtree(d, ignore_errors=True); raise
    except Exception as e:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, f"Could not read {'the NX file' if native else 'STEP'}: {e}")
    model = str(src) if native and src.suffix.lower() == ".prt" and len(rows) == 1 else None   # one NX part: its NX drawing is linked to it
    if not model: src.unlink()   # read: the model lives in the geometry process
    # The file name is a title-block default, never a path.
    SESS[sid] = dict(file_name=Path(file.filename or "").name[:60], names=[r["name"] for r in rows], nx={}, model=model); BYHASH[h] = (sid, comps, warnings)
    while len(SESS) > MAX_SESSIONS: drop(next(iter(SESS)))   # the new session is last
    return {"sid": sid, "hash": h, "components": comps, "warnings": warnings, "nx": nxpackage.runner() is not None}

@app.get("/api/models/{sid}/parts")
async def parts(sid: str):
    """Component list: stable index id, source name and the tolerance colours found on the part."""
    session(sid); rows = await run_in("geo", worker.parts, sid, *palette())
    return {"sid": sid, "parts": [{"id": i, **r} for i, r in enumerate(rows)]}

Short = lambda n=40: Field("", max_length=n)   # title-block text: long values give 422, not a clipped sheet

class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")   # a misspelt field is an error, not silently ignored

class Revision(Strict):
    rev: str = Field(max_length=4); description: str = Field(max_length=40); date: str = Short(12)

class GeneralTol(Strict):
    places: str = Field(max_length=12); tol: str = Field(max_length=12)

class Meta(Strict):
    """Title block. Empty strings fall back to the sheet defaults; file_name defaults to the uploaded STEP name."""
    pos: str = Short(); description: str = Short(); quantity: str = Short(8); material: str = Short(); heat: str = Short()
    tool_number: str = Short(); tool_type: str = Short(); dl: str = Short(8); sheet_no: str = Short(12); date: str = Short(12)
    drawn_by: str = Short(); drawn_2d: str = Short(); checked_by: str = Short(); approved_by: str = Short()
    file_name: str = Short(60); company: str = Short(24)
    revisions: list[Revision] = Field(default_factory=list, max_length=4)
    general_tol: list[GeneralTol] = Field(default_factory=list, max_length=6)

class Engraving(Strict):
    """Engraving table: character height and depth in mm, mirrored text, cavity ids such as 1A or a range 1A-8A."""
    height: float = Field(1.0, gt=0, le=20)
    depth: float = Field(0.1, gt=0, le=5)
    mirrored: bool = False
    cavities: list[Annotated[str, Field(pattern=r"^[0-9A-Z]{1,4}(-[0-9A-Z]{1,4})?$")]] = Field(default_factory=list, max_length=32)

AxisDatum = Literal["min", "max", "centre", "origin"] | Annotated[float, Field(ge=0, le=10000)]   # a number = mm from the low edge

class Datum(Strict):
    """Where 0.000 sits on each drawing axis: x left-right and y front-back in the top view, z height.
    min / max = that edge, centre, origin = model origin, or mm in from the low edge (checked against the part)."""
    x: AxisDatum = "max"; y: AxisDatum = "max"; z: AxisDatum = "min"

Point = Annotated[list[Annotated[float, Field(ge=-1e5, le=1e5)]], Field(min_length=3, max_length=3)]   # model mm

SheetPoint = Annotated[list[Annotated[float, Field(ge=0, le=drawing.W_SHEET)]], Field(min_length=2, max_length=2)]   # sheet mm, y up

# A tolerance cell as typed in SolidWorks' Geometric Tolerance dialog: Ø or SØ, a number, then material modifiers
# in brackets (drawing.GDT_MODIFIERS: M L S T F P ST U), e.g. "Ø0.02(M)". A datum: A, A-B, then (M), (L) or (S).
GDT_TOL = r"^(SØ|Ø)?([0-9]+([.,][0-9]+)?|[.,][0-9]+)(\((M|L|S|T|F|P|ST|U)\))*$"
GdtDatum = Annotated[str, Field(pattern=r"^[A-Z]{1,2}(-[A-Z]{1,2})?(\([MLS]\))?$")]

class GdtRow(Strict):
    """One frame of a feature control frame: [symbol | tolerance 1 | tolerance 2 | primary | secondary | tertiary]."""
    symbol: Literal[tuple(drawing.GDT_SYMBOLS)]
    tol1: str = Field(max_length=24, pattern=GDT_TOL)
    tol2: str = Field("", max_length=24, pattern=GDT_TOL.replace("^(", "^$|^(", 1))
    datums: list[GdtDatum] = Field(default_factory=list, max_length=3)

class Gdt(Strict):
    """GD&T placed by hand on the sheet, as SolidWorks' Geometric Tolerance and Datum Feature annotations:
    kind 'frame' = a feature control frame of one or two rows (composite: one symbol cell for both, below: a note
    under it), 'datum' = a datum feature symbol. at = its lower-left corner, to = where its leader arrow or datum
    triangle touches (none: no leader)."""
    kind: Literal["frame", "datum"]
    rows: list[GdtRow] = Field(default_factory=list, max_length=2)
    composite: bool = False
    below: str = Field("", max_length=60, pattern=r"^[^\x00-\x1f]*$")
    letter: str = Field("A", pattern=r"^[A-Z]{1,2}$")   # the datum feature's letter
    at: SheetPoint
    to: SheetPoint | None = None

    @model_validator(mode="after")
    def _frame_has_a_row(self):
        if self.kind == "frame" and not self.rows: raise ValueError("a feature control frame needs a row: symbol and tolerance")
        return self

class CustomDim(Strict):
    """A point-to-point dimension picked in the 3D viewer: two points in model coordinates (mm)."""
    a: Point; b: Point

    @model_validator(mode="after")
    def apart(self):
        if math.dist(self.a, self.b) < 1e-3: raise ValueError("the two points of a custom dimension must differ")
        return self

class TextEdit(Strict):
    """A hand edit of one sheet text: i = its data-i in the SVG, was = the text it replaces (the edit is skipped
    when that text differs), text = new text ('' hides it, None keeps it), dx / dy = move in sheet mm."""
    i: int = Field(ge=0, le=100000)
    was: str = Field(max_length=200)
    text: str | None = Field(None, max_length=80)   # None: keep the text (a moved label)
    dx: float = Field(0, ge=-420, le=420)
    dy: float = Field(0, ge=-300, le=300)

class DrawingRequest(Strict):   # an unknown field is a 422, not silently dropped (README promises this)
    """Validated body for /api/drawing: bad ids, parts, modes, orientations and field lengths give HTTP 422."""
    sid: str = Field(pattern=f"^{SID_RE.pattern}$")
    comp: int = Field(ge=0)
    mode: Literal[MODES]
    meta: Meta = Field(default_factory=Meta)
    orient: Literal[ORIENTS] = "auto"
    hidden: bool = True
    datum: Literal["model", "corner"] | Datum = "model"   # model origin, the mold-standard corner (top right of TOP, bottom face), or per axis
    repeats: bool = True                           # False: a level dimensioned in one view is not dimensioned again in the others
    reference: bool = True                         # only the measurements the reference drawings show, each once (reference.py); then repeats is ignored
    wire_cut: bool = False                         # a pocket or slot is wire cut: print the wire-cut allowance note
    engraving: Engraving | None = None             # draw the engraving table when given
    custom_dims: list[CustomDim] = Field(default_factory=list, max_length=20)   # measured in 3D, marked C1, C2 ...
    text_edits: list[TextEdit] = Field(default_factory=list, max_length=500)   # texts changed, moved or hidden on the sheet
    gdt: list[Gdt] = Field(default_factory=list, max_length=100)   # feature control frames and datum symbols placed by hand

    paint: dict[Annotated[int, Field(ge=0)], Annotated[str, Field(pattern=r"^[a-z0-9_]{1,24}$")]] = Field(default_factory=dict, max_length=20000)   # face index -> colour key, painted in 3D

    def opts(self): return self.model_dump(exclude={"sid", "comp", "mode"})

async def make_drawing(sid, comp, mode, opts):
    """One builder for both routes. The cache key covers every input that changes the sheet."""
    m = session(sid); name = component(m, comp)
    if not opts["meta"].get("file_name"): opts["meta"]["file_name"] = m.get("file_name", "")
    key = (sid, comp, mode, json.dumps(opts, sort_keys=True), PALETTE_GEN[0])
    if key in DRAWINGS: return DRAWINGS[key]
    if key not in BUILDING:   # shield: a client that goes away does not cancel a build others wait on
        BUILDING[key] = t = asyncio.ensure_future(_build_and_store(key, sid, comp, name, mode, opts))
        t.add_done_callback(lambda _: BUILDING.pop(key, None))
    return await asyncio.shield(BUILDING[key])

async def _build_and_store(key, sid, comp, name, mode, opts):
    """Build the sheet and write SVG/DXF/PDF in the geometry process, then cache the response."""
    stem = f"drawing_{comp}_{mode}_{hashlib.sha1(f'{key[3]}{key[4]}'.encode()).hexdigest()[:8]}"   # options + colour table: a download always matches its sheet
    try: svg, legend, err, ref = await run_in("geo", worker.build, sid, comp, mode, opts, str(ROOT / sid), stem, *palette())
    except drawing.DatumError as e: raise HTTPException(422, str(e))
    if sid not in SESS: raise HTTPException(404, "unknown model")   # dropped by a newer upload while it was built
    if key[4] != PALETTE_GEN[0]: return await make_drawing(sid, comp, mode, opts)   # the colour table changed during the build: build again
    files = {k: f"{stem}.{k}" for k in ("svg", "dxf", "pdf") if k != "pdf" or not err}
    body = {"sid": sid, "component": {"id": comp, "name": name}, "mode": mode, "orient": opts["orient"], "hidden": opts["hidden"],
            "svg": svg, "legend": legend, "pdf_error": err, "reference": ref,
            "files": {**{k: f"/api/files/{sid}/{v}" for k, v in files.items()}, "prt": f"/api/nx-prt/{sid}/{stem}"}}
    if len(DRAWINGS) >= CACHE_MAX: DRAWINGS.pop(next(iter(DRAWINGS)))
    DRAWINGS[key] = body
    return body

def nx_sheet(sid, stem):
    """(session, sheet file for NX, part name) of a drawing made by /api/drawing."""
    m = session(sid); p = ROOT / sid / f"{stem}.json"
    if not FILE_RE.fullmatch(f"{stem}.svg") or not p.is_file(): raise HTTPException(404, "unknown drawing")
    return m, p, component(m, int(stem.split("_")[1]))

@app.post("/api/nx-prt/{sid}/{stem}")
async def make_nx_prt(sid: str, stem: str):
    """Have the NX on this PC make the sheet, edits and all, as <part>_dwg.prt: answers when it is ready to download. 503 without NX."""
    m, sheet, name = nx_sheet(sid, stem)
    if not nxpackage.runner(): raise HTTPException(503, "This PC has no Siemens NX: use the NX package on one that has")
    if stem not in m["nx"]:
        key = ("nx", sid, stem)
        if key not in BUILDING:   # a second identical request waits for the same NX run
            BUILDING[key] = t = asyncio.ensure_future(_draw_in_nx(m, sid, stem, sheet, name))
            t.add_done_callback(lambda _: BUILDING.pop(key, None))
        await asyncio.shield(BUILDING[key])
    _, report, check = m["nx"][stem]
    return {"report": report, "check": check, "file": f"/api/nx-prt/{sid}/{stem}"}

async def _draw_in_nx(m, sid, stem, sheet, name):
    job = ROOT / sid / f"nx_{stem}"
    try: m["nx"][stem] = await asyncio.to_thread(nxpackage.draw, sheet, name, job, m.get("model"))
    except Exception as e:
        shutil.rmtree(job, ignore_errors=True)   # so that it can be tried again
        if sid not in SESS: raise HTTPException(404, "unknown model")   # dropped by a newer upload meanwhile
        if isinstance(e, ValueError): raise HTTPException(400, f"NX could not draw {name}: {e}")
        raise

@app.get("/api/nx-prt/{sid}/{stem}")
def nx_prt(sid: str, stem: str):
    """The finished NX drawing."""
    m, _, _ = nx_sheet(sid, stem); made = m["nx"].get(stem)
    if not made or not made[0].is_file(): raise HTTPException(404)
    return FileResponse(made[0], filename=made[0].name)

@app.get("/api/nx-package/{sid}/{stem}")
def nx_package(sid: str, stem: str):
    """A ZIP that makes the drawing on another PC with NX."""
    m, sheet, name = nx_sheet(sid, stem); file = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return Response(nxpackage.build(sheet, name, m.get("model")), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{file}_NX.zip"'})

class Tol(Strict):
    """One mode's rule: pm = ± value, sr = max steel removal per side, ref = see the 2D drawing (no value)."""
    kind: Literal["pm", "sr", "ref"]
    value: float = Field(0, ge=0, le=1)

    @model_validator(mode="after")
    def value_fits_kind(self):
        if self.kind != "ref" and self.value <= 0: raise ValueError("a ± or steel-removal tolerance needs a value above 0")
        if self.kind == "ref": self.value = 0
        return self

class Tols(Strict):
    PROTO: Tol; NCT: Tol; CT: Tol

class Colour(Strict):
    """A new colour rule. rgb as #RRGGBB, the colour faces carry in the STEP file; nx = NX colour number;
    functional = dimensions touching it are critical (own tight tolerance) instead of general tolerance."""
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9 ]{0,23}$")
    nx: int = Field(ge=1, le=216)
    rgb: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    area: str = Field(min_length=1, max_length=40)
    remark: str = Field("", max_length=60)
    functional: bool = False
    tol: Tols

@app.get("/api/colours")
def colours():
    """The colour tolerance table: built-in rules first, then colours added here."""
    return {"modes": MODES, "colours": tolerances.colour_rows()}

KEY_RE = re.compile(r"[a-z0-9_]{1,24}")

def change_palette(fn, *args):
    """Run one palette change, mapping its errors to HTTP codes. Every change can alter a sheet: the geometry
    process re-matches loaded models at their next call (worker._sync), and cached drawings and the same-file
    upload shortcut (its meshes carry the old colours) are dropped."""
    with PALETTE_LOCK:
        try: out = fn(*args)
        except PermissionError as e: raise HTTPException(403, str(e))
        except LookupError as e: raise HTTPException(404, str(e))
        except ValueError as e: raise HTTPException(409, str(e))
        except (RuntimeError, OSError) as e: raise HTTPException(503, f"colours not saved: {e}")
        PALETTE_GEN[0] += 1; DRAWINGS.clear(); BYHASH.clear()
    return out

def colour_args(c):
    return (c.name.strip(), c.nx, tuple(int(c.rgb[i:i + 2], 16) for i in (1, 3, 5)), c.area.strip(), c.remark.strip(),
            c.functional, {m: (t.kind, t.value) for m, t in c.tol})

def added_key(key):
    if not KEY_RE.fullmatch(key): raise HTTPException(404, "unknown colour")
    return key

@app.post("/api/colours", status_code=201)
def add_colour(c: Colour):
    """Add a colour rule (saved in backend/colours.json). 409 on a clashing name, NX code or RGB.
    Faces of models already loaded match it from their next drawing."""
    return change_palette(tolerances.add_colour, *colour_args(c))

@app.put("/api/colours/{key}")
def edit_colour(key: str, c: Colour):
    """Change any colour, built-in or added; models already loaded take the new tolerance and RGB at their next drawing."""
    return change_palette(tolerances.update_colour, added_key(key), *colour_args(c))

@app.delete("/api/colours/{key}", status_code=204)
def delete_colour(key: str):
    """Remove an added colour (faces already loaded in it get the general tolerance), or reset an edited built-in
    to the colour-coding sheet's values. 403 for a built-in with no changes."""
    change_palette(tolerances.delete_colour, added_key(key))

@app.post("/api/drawing")
async def make(r: DrawingRequest):
    return await make_drawing(r.sid, r.comp, r.mode, r.opts())

class DatumPick(Strict):
    """A point clicked on a part in the 3D view (model mm), to snap to a datum for that part and orientation."""
    sid: str = Field(pattern=f"^{SID_RE.pattern}$")
    comp: int = Field(ge=0)
    orient: Literal[ORIENTS] = "auto"
    point: Point

@app.post("/api/datum_pick")
async def datum_pick(r: DatumPick):
    """Hole centre or face level under the clicked point, as per-axis offsets for DrawingRequest.datum (null = not set).
    422 when the point is on no usable face."""
    component(session(r.sid), r.comp)
    try: return await run_in("geo", worker.datum_pick, r.sid, r.comp, r.point, r.orient)
    except drawing.DatumError as e: raise HTTPException(422, str(e))

@app.get("/api/models/{sid}/parts/{part}/drawing")
async def part_drawing(sid: str, part: int, mode: str = "PROTO", orient: str = "auto", hidden: bool = True):
    """Same drawing as POST /api/drawing, addressed by model id and stable component id."""
    component(session(sid), part)   # 404 before the request model sees a bad id
    r = DrawingRequest(sid=sid, comp=part, mode=check_mode(mode), orient=check_orient(orient), hidden=hidden)
    return await make_drawing(sid, part, r.mode, r.opts())

@app.get("/api/files/{sid}/{name}")
def files(sid: str, name: str):
    # allowlist first, then the resolved-path check as a second guard
    if not SID_RE.fullmatch(sid) or not FILE_RE.fullmatch(name): raise HTTPException(404)
    p = (ROOT / sid / name).resolve()
    if ROOT.resolve() not in p.parents or not p.exists(): raise HTTPException(404)
    return FileResponse(p, filename=name)

async def _read_sheet(file):
    """An uploaded sheet -> (name, kind, records, data); 422 when it cannot be read. No OCP here: a thread is enough."""
    data = await read_limited(file, MAX_SHEET_MB); name = Path(file.filename or "sheet").name
    def parse(): kind = sheetdata.kind_of(name, data); return kind, sheetdata.read(name, data)
    try: kind, recs = await asyncio.to_thread(parse)
    except sheetdata.SheetError as e: raise HTTPException(422, str(e))
    except Exception as e: raise HTTPException(422, f"Could not read the sheet: {e}")
    return name, kind, recs, data

def _xlsx(name, book, **headers):
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(name).stem)[:60] or "sheet"   # a header is Latin-1 only
    return Response(book, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"', **headers})

@app.post("/api/sheet-to-excel")
async def sheet_to_excel(file: UploadFile):
    """A 2D sheet this app exported (SVG, DXF or PDF) -> an Excel workbook of its dimensions, title block, notes and tables."""
    name, kind, recs, _ = await _read_sheet(file)
    return _xlsx(name, xlsx.workbook(sheetdata.tables(recs, kind)), **{"X-Sheet-Source": sheetdata.source(recs)})   # tags / layout / text

@app.post("/api/sheet-read")
async def sheet_read(file: UploadFile):
    """The same tables as JSON, for the Drawing to Excel page to review: kind, source (tags / layout / text), how,
    view (an SVG's viewBox [x, y, w, h], to lay balloons over it; else null) and sheets [{name, header, rows}]."""
    name, kind, recs, data = await _read_sheet(file)
    vb = re.search(rb'viewBox="([-\d.\s,]+)"', data[:4096]) if kind == "svg" else None
    try: view = [float(v) for v in vb.group(1).replace(b",", b" ").split()] if vb else None
    except ValueError: view = None   # '0..1': no frame, the page draws the texts instead
    if view and (len(view) != 4 or not all(map(math.isfinite, view))): view = None
    src = sheetdata.source(recs)
    return {"kind": kind, "source": src, "how": sheetdata.SOURCES[src], "view": view,
            "sheets": [{"name": n, "header": h, "rows": r} for n, h, r in sheetdata.tables(recs, kind)]}

Cell = str | float | int | None
MAX_CELLS = 4_000_000   # a big sheet's All text (200k texts x 11) fits; bounds the memory one request takes
class SheetTable(Strict):
    name: str = Field(min_length=1, max_length=31)
    header: list[Annotated[str, Field(max_length=60)]] = Field(max_length=40)
    rows: list[Annotated[list[Annotated[Cell, Field(union_mode="left_to_right")]], Field(max_length=40)]] = Field(max_length=1_048_575)   # Excel's row limit; size is capped by MAX_CELLS

class Workbook(Strict):
    name: str = Field(min_length=1, max_length=120)
    sheets: list[SheetTable] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def short_texts(self):
        if sum(len(r) for t in self.sheets for r in t.rows) > MAX_CELLS: raise ValueError(f"more than {MAX_CELLS:,} cells in the workbook")
        if any(isinstance(c, str) and len(c) > 2000 for t in self.sheets for r in t.rows for c in r): raise ValueError("a cell is longer than 2000 characters")
        return self

@app.post("/api/tables-to-excel")
def tables_to_excel(req: Workbook):
    """The tables as reviewed on the page (rows confirmed, deleted or marked missed) -> .xlsx."""
    return _xlsx(req.name, xlsx.workbook([(t.name, t.header, t.rows) for t in req.sheets]))

# Built React UI (see frontend/README.md: bun run build). check_dir=False keeps the API usable before a build.
DIST = Path(__file__).parent.parent / "frontend" / "dist"
app.mount("/", StaticFiles(directory=DIST, html=True, check_dir=False))
