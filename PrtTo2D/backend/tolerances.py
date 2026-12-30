"""Colour -> tolerance rules (from COLOR_CODING.pptx). Edit here to change rules.
kind: pm = +/- value (mm) | sr = max steel removal per side (mm) | ref = see 2D drawing
rgb is the display/match colour (sRGB 0-255); tune it to your NX export if needed."""
import json, math, os, re
from pathlib import Path
def T(p, n, c): return {"PROTO": p, "NCT": n, "CT": c}
PALETTE = {
 "orange":       dict(nx=78,  rgb=(255,153,0),   name="ORANGE",       area="PART AREA", remark="",
                      **T(("pm",.02),("pm",.01),("pm",.01))),
 "medium_steel": dict(nx=129, rgb=(176,190,197), name="MEDIUM STEEL", area="FITTING AREA", remark="",
                      **T(("sr",.005),("sr",.005),("sr",.0025))),
 "medium_pink":  dict(nx=109, rgb=(255,200,230), name="MEDIUM PINK",  area="NON FUNCTIONAL SURFACE", remark="",
                      **T(("pm",.1),("pm",.1),("pm",.1))),
 "brown":        dict(nx=125, rgb=(153,102,51),  name="BROWN",        area="ADDL STEEL STOCK/REMOVAL", remark="",
                      **T(("ref",0),("ref",0),("ref",0))),
 "red":          dict(nx=186, rgb=(255,0,0),     name="RED",          area="MODIFIED AREA (FOR ABOVE)", remark="",
                      **T(("ref",0),("ref",0),("ref",0))),
 "green":        dict(nx=36,  rgb=(0,255,0),     name="GREEN",        area="SHUTOFF / MATCHING AREA",
                      remark="NO STEP/UNDERCUT, KEEP SHARP CORNERS", **T(("sr",.01),("sr",.01),("sr",.005))),
 "magenta":      dict(nx=181, rgb=(255,0,255),   name="MAGENTA",      area="MODIFIED SHUTOFF / MATCHING",
                      remark="NO STEP/UNDERCUT, KEEP SHARP CORNERS", **T(("sr",.01),("sr",.01),("sr",.005))),
 "cyan":         dict(nx=31,  rgb=(0,255,255),   name="CYAN",         area="SEALING AREA",
                      remark="POLISH SURFACE", **T(("pm",.02),("pm",.01),("pm",.01))),
 "yellow":       dict(nx=6,   rgb=(255,255,0),   name="YELLOW",       area="MODIFIED SEALING AREA",
                      remark="POLISH SURFACE", **T(("pm",.02),("pm",.01),("pm",.01))),
}
MATCH_MAX_DIST = 90  # max RGB distance to accept a colour match

def classify(rgb):
    """The colour rule for a face: rgb from a STEP file (nearest rule), or the NX colour number from a .prt (exact)."""
    if rgb is None: return None
    if isinstance(rgb, int): return next((k for k, p in PALETTE.items() if p["nx"] == rgb), None)
    best = min(PALETTE, key=lambda k: sum((a-b)**2 for a, b in zip(rgb, PALETTE[k]["rgb"])))
    d = sum((a-b)**2 for a, b in zip(rgb, PALETTE[best]["rgb"])) ** .5
    return best if d <= MATCH_MAX_DIST else None

def tol_text(t):
    k, v = t
    return {"pm": f"\u00b1{v:g}", "sr": f"{v:g} MAX STEEL REMOVAL/SIDE", "ref": "TOL: REF 2D DWG"}[k]

def governing(codes, mode):
    """Tightest numeric tolerance among the colours; 'ref' only if nothing numeric; default +/-0.1."""
    best = None
    for c in codes:
        if c not in PALETTE: continue   # no colour, or one deleted since the file was read
        t = PALETTE[c][mode]
        rank = t[1] if t[0] != "ref" else 1e3
        if best is None or rank < best[0]: best = (rank, t)
    return best[1] if best else ("pm", .1)


# Hole diameter -> plus-side tolerance per mode, printed Ø +tol/0: a toolmaker can always open a hole
# up, never close it. Rows: (diameter below, PROTO, NCT, CT) in mm; the first row that fits wins.
# Values from the reference detail 36048581-PM-A-3050 (Ø2.500 +0.005, Ø3.00 and Ø4.00 +0.01); a fitted
# hole is no looser on a proto tool, so every mode shares them.
HOLE_TOL = ((3.0, .005, .005, .005), (10.0, .01, .01, .01), (math.inf, .02, .02, .02))

def hole_tol(dia, mode):
    row = next(r for r in HOLE_TOL if dia < r[0] - 1e-6)
    return row[1 + ("PROTO", "NCT", "CT").index(mode)]

# Steel-safe direction: a mold is fitted by removing steel, never by adding it, so a tolerance lies
# on the side that steel removal moves the size towards.
#   grow   (hole, pocket, slot, radius, mating): removal makes them larger  -> +tol / 0
#   shrink (boss, shutoff):                      removal makes them smaller -> 0 / -tol
#   anything else: pm -> +tol / -tol, sr (max steel removal per side) -> 0 / -tol, ref -> None (REF 2D DWG)
GROW, SHRINK = {"hole", "pocket", "slot", "radius", "mating"}, {"boss", "shutoff"}

def limits(feature, tol):
    """(upper, lower) deviation in mm for a feature kind and a colour tolerance (kind, value); None for ref."""
    k, v = tol
    if k not in ("pm", "sr"): return None
    if feature in GROW: return (v, 0.0)
    if feature in SHRINK or k == "sr": return (0.0, -v)
    return (v, -v)

# Critical = a dimension that touches a functional colour (part area, fitting, shut-off, sealing) or a
# fitted hole: it gets its own tight tolerance. Every other dimension prints plain and falls under the
# title block's general tolerance, so the sheet does not tolerance every number.
FUNCTIONAL = {"orange", "medium_steel", "green", "magenta", "cyan", "yellow"}
TIGHT = T(("pm", .02), ("pm", .01), ("pm", .01))   # a critical dimension with no functional colour (hole positions)

def critical(codes): return bool(FUNCTIONAL.intersection(codes))


# Colours added or edited in the app (/api/colours) live in colours.json next to this file and are laid over
# PALETTE at import. A row whose key is a built-in colour is an edit of it; deleting that row restores the
# built-in values below. A file that cannot be read is never written over.
MODES = ("PROTO", "NCT", "CT")
CUSTOM_FILE = Path(__file__).with_name("colours.json")
BUILTIN = frozenset(PALETTE)
DEFAULTS = {k: (dict(p), k in FUNCTIONAL) for k, p in PALETTE.items()}   # the colour-coding sheet's own values
_custom = []   # rows as stored in CUSTOM_FILE; None when the file exists but is unreadable

def _apply(c):
    PALETTE[c["key"]] = dict(nx=c["nx"], rgb=tuple(c["rgb"]), name=c["name"], area=c["area"], remark=c["remark"],
                             **{m: (c["tol"][m][0], float(c["tol"][m][1])) for m in MODES})
    (FUNCTIONAL.add if c["functional"] else FUNCTIONAL.discard)(c["key"])

def load_custom(path=None):
    """Lay the saved colours over PALETTE. An unreadable file changes nothing and blocks changes until it is fixed."""
    global _custom
    path = path or CUSTOM_FILE
    if not path.exists(): _custom = []; return
    before = dict(PALETTE), set(FUNCTIONAL)
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        for c in rows: _apply(c)
        _custom = rows
    except (ValueError, KeyError, TypeError, IndexError) as e:   # undo the rows applied before the bad one
        PALETTE.clear(); PALETTE.update(before[0]); FUNCTIONAL.clear(); FUNCTIONAL.update(before[1])
        _custom = None; print(f"colours: {path} is unreadable ({e!r}); colour changes are off until it is fixed")

def _slug(name): return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")

def _row(key, name, nx, rgb, area, remark, functional, tol, skip=None):
    """A stored colour row, after checking that no other colour (skip = the one being edited) has its name, NX code or RGB."""
    for k, p in PALETTE.items():
        if k == skip: continue
        if k in (key, _slug(name)): raise ValueError(f"a colour named {p['name']} already exists")
        if p["nx"] == nx: raise ValueError(f"NX colour {nx} is already {p['name']}")
        if tuple(p["rgb"]) == tuple(rgb): raise ValueError(f"RGB {tuple(rgb)} is already {p['name']}")
    return dict(key=key, name=name.upper(), nx=nx, rgb=list(rgb), area=area.upper(), remark=remark.upper(), functional=functional,
                tol={m: [tol[m][0], tol[m][1]] for m in MODES})

def _save(rows, path):
    """Write the added colours: to a temp file, then rename, so a crash never leaves half a file."""
    if _custom is None: raise RuntimeError(f"{path.name} is unreadable; fix or move it before changing colours")
    tmp = path.with_name(path.name + ".tmp"); tmp.write_text(json.dumps(rows, indent=1), encoding="utf-8"); os.replace(tmp, path)

def _saved(key):
    """Index of key's row in colours.json, or None. LookupError for a key that is no colour at all."""
    if key not in PALETTE: raise LookupError(f"no colour {key}")
    return next((i for i, c in enumerate(_custom or []) if c["key"] == key), None)

def add_colour(name, nx, rgb, area, remark, functional, tol, path=None):
    """Add a colour rule and save it. tol = {mode: (kind, value)}. ValueError on a clash with an existing
    name, NX code or RGB; RuntimeError when the colour file is unreadable. Returns its colour_rows() row."""
    path = path or CUSTOM_FILE; c = _row(_slug(name), name, nx, rgb, area, remark, functional, tol)
    _save(_custom + [c] if _custom is not None else None, path)
    _custom.append(c); _apply(c)
    return next(r for r in colour_rows() if r["key"] == c["key"])

def update_colour(key, name, nx, rgb, area, remark, functional, tol, path=None):
    """Change any colour, built-in or added. Its key stays, so faces of files already read keep the colour
    and take the new tolerance at their next drawing. Errors as add_colour, plus LookupError for an unknown key."""
    path = path or CUSTOM_FILE; i = _saved(key); c = _row(key, name, nx, rgb, area, remark, functional, tol, skip=key)
    rows = _custom or []
    _save(rows + [c] if i is None else rows[:i] + [c] + rows[i + 1:], path)
    if i is None: _custom.append(c)
    else: _custom[i] = c
    _apply(c)
    return next(r for r in colour_rows() if r["key"] == key)

def delete_colour(key, path=None):
    """Delete an added colour, or reset an edited built-in to the colour-coding sheet's values.
    Faces of files already read in a deleted colour count as uncoloured from then on.
    PermissionError for a built-in that was never edited (nothing to reset)."""
    path = path or CUSTOM_FILE; i = _saved(key)
    if i is None:
        if key in BUILTIN: raise PermissionError(f"{PALETTE[key]['name']} is built in and has no changes to reset")
        raise LookupError(f"no saved colour {key}")
    _save(_custom[:i] + _custom[i + 1:], path)
    del _custom[i]
    if key in BUILTIN:
        p, fn = DEFAULTS[key]; PALETTE[key] = dict(p); (FUNCTIONAL.add if fn else FUNCTIONAL.discard)(key)
    else: PALETTE.pop(key); FUNCTIONAL.discard(key)

def colour_rows():
    """The colour table as the app shows it, in PALETTE order: built-in rows (edited = changed in the app) first, then added ones."""
    return [dict(key=k, name=p["name"], nx=p["nx"], rgb=list(p["rgb"]), area=p["area"], remark=p["remark"],
                 functional=k in FUNCTIONAL, builtin=k in BUILTIN, edited=k in BUILTIN and any(c["key"] == k for c in _custom or []),
                 tol={m: dict(kind=p[m][0], value=p[m][1], text=tol_text(p[m])) for m in MODES}) for k, p in PALETTE.items()]

load_custom()
