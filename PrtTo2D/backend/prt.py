"""Native NX uploads (.prt, or a .zip of them) without NX: the displayed solid bodies with their face colours, as cad.load_step gives them."""
import io, zipfile
from collections import Counter
from pathlib import Path, PurePosixPath
import nxprt, xt, xtsolid
from cad import NoSolids, faces_of
from tolerances import PALETTE, classify
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.TopoDS import TopoDS

MAX_UNZIPPED_MB = 1000
GEOMETRY, DISPLAY = "/Root/UG_PART/UG_PART", "/Root/FastLoad/RMFastLoad"

def is_prt(name): return name.lower().endswith((".prt", ".zip"))

def part_files(name, data):
    """[(part name, bytes)]; folders inside a ZIP are ignored."""
    if not name.lower().endswith(".zip"): return [(PurePosixPath(name).stem, data)]
    try: z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile: raise ValueError("the ZIP is damaged")
    items = [i for i in z.infolist() if i.filename.lower().endswith(".prt")]
    if not items: raise ValueError("the ZIP holds no .prt file")
    if sum(i.file_size for i in items) > MAX_UNZIPPED_MB << 20: raise ValueError(f"the ZIP holds more than {MAX_UNZIPPED_MB} MB of parts")
    return [(PurePosixPath(i.filename.replace("\\", "/")).stem, z.read(i)) for i in items]

def _bodies(data):
    """The displayed bodies, largest first: [(faces sorted by node id, body, [NX colour numbers] or None)], and notes for the user."""
    S = nxprt.sections(data); part = lambda n: data[S[n][0]:sum(S[n])] if n in S else b""
    ug, found, notes = part(GEOMETRY), [], []
    for _, x in nxprt.streams(ug):
        root, _, _ = xt.read(x)
        body = root.body if root and root.kind == "WORLD" else None   # the other roots are the features' tool bodies
        while body:
            fs = sorted((f for sh in xtsolid.shells(body) for f in sh), key=lambda f: f.node_id)
            if fs: found.append((fs, body))
            body = body.next
    if not found: return [], []
    found.sort(key=lambda b: -len(b[0])); counts = [len(fs) for fs, _ in found]
    # shortcut: a body is known as displayed, and its colours are found, by its face count alone; ceiling: two bodies with the same count.
    tables = nxprt.colour_tables(part(DISPLAY), counts) or nxprt.colour_tables(ug, counts)
    out = []
    for n in sorted(set(counts), reverse=True):
        same = [b for b in found if len(b[0]) == n]; t = tables.get(n, [])
        if t and len(t) != len(same): notes.append(f"{len(same)} bodies with {n} faces but {len(t)} set(s) of face colours: check their colours.")
        out += [(fs, body, c) for (fs, body), c in zip(same, t)]
    if not out:
        out = [(*found[0], None)]; notes.append("No face colours found, so no colour tolerances; the largest body is shown.")
    return out, notes

def load(name, data):
    """-> (comps, warnings)."""
    comps, warnings, rules = [], [], {p["nx"] for p in PALETTE.values()}
    files = part_files(name, data)
    for part, d in files:
        try: bodies, notes = _bodies(d)
        except ValueError as e:
            if len(files) == 1: raise
            warnings.append(f"{part} is left out: {e}."); continue
        if not bodies: warnings.append(f"{part} holds no solid of its own (an assembly or a drawing)."); continue
        for i, (fs, body, colours) in enumerate(bodies):
            label = part if i == 0 else f"{part} (body {i + 1})"
            try: shape, made, _ = xtsolid.solid(body); solid = TopoDS.Solid_s(shape)
            except Exception as e:   # OCP raises its own types
                if i: warnings.append(f"{label} is left out: {e}."); continue
                if len(files) > 1: warnings.append(f"{label} is left out: its shape could not be rebuilt ({e})."); break
                raise ValueError(f"the shape could not be rebuilt ({e})")
            if not BRepCheck_Analyzer(solid).IsValid(): notes.append("The rebuilt shape has a flaw: check this drawing against the model.")
            nx = dict(zip((f.node_id for f in fs), colours or ())); node = {t: f.node_id for t, f in made}; same = faces_of(solid)
            rgb = [next((nx.get(n) for t, n in node.items() if t.IsSame(f)), None) for f in same]
            if None in rgb and colours: notes.append(f"{rgb.count(None)} face(s) have no colour.")
            odd = Counter(c for c in rgb if c is not None and c not in rules)
            if odd: notes.append("No tolerance rule for " + ", ".join(f"NX colour {c} ({k} face{'s' * (k > 1)})" for c, k in sorted(odd.items())) + ".")
            if i: notes.append(f"Body {i + 1} ({len(fs)} faces) may be a hidden or construction body.")
            comps.append(dict(name=label, solid=solid, rgb=rgb, faces=[(f, classify(c)) for f, c in zip(same, rgb)]))
        warnings += [f"{part}: {n}" for n in notes]
    if len(files) > 1: warnings.append("Parts from a ZIP are shown each in its own coordinates, not in their assembly positions.")
    if not comps: raise NoSolids(" ".join(["no solid found in the file.", *warnings[:3]]))
    return comps, warnings
