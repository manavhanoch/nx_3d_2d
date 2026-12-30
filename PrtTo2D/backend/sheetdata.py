"""Read a 2D sheet this app exported (SVG, DXF or PDF) back into its values, as tables for an Excel workbook.

Every text the sheet draws carries tags (drawing.Sheet.role): what it is (k: ordinate, callout, custom, title block,
revision, general tolerance, note, colour legend, engraving ...), its view (v), axis (a), table field (f) and part of a
measurement label (p: value, upper, lower, star, note), and the label it belongs to (g). SVG keeps them on each <text>
(data-tag), DXF as XDATA on each TEXT, PDF packed in its Keywords. The texts themselves are read from the file, so a
value edited in the app or in CAD comes through as edited. A file with no tags (made elsewhere, or before tags were
added) still gives every text, and each one that reads as a dimension, in the Dimensions and All text sheets.
"""
import base64, json, math, re, zlib
import xml.etree.ElementTree as ET
from drawing import XDATA_APP, PDF_KEY

KINDS = ("svg", "dxf", "pdf")
MAX_DATA = 20 << 20   # unpacked PDF sheet data: far above any sheet, stops a zip bomb


class SheetError(ValueError):
    """The file cannot be read as a sheet; the API answers 422 with the message."""


def kind_of(name, data):
    """svg / dxf / pdf from the file name, checked against the first bytes."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    head = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n")
    ok = {"pdf": head.startswith(b"%PDF"), "svg": head.startswith(b"<") and b"<svg" in data[:4096],
          "dxf": head[:1].isdigit() or head.startswith(b"AutoCAD Binary DXF")}
    if ext not in KINDS: raise SheetError("Choose an .svg, .dxf or .pdf sheet")
    if not ok[ext]: raise SheetError(f"This file is not a readable .{ext} sheet")
    return ext


def read(name, data):
    """[{t, x, y, h, r, k?, v?, a?, f?, p?, g?, ...}] for every text in the sheet file (sheet mm, y up).
    A file without tags gets est = 1 on every text and what guess() can tell from the layout."""
    recs = _clean({"svg": _svg, "dxf": _dxf, "pdf": _pdf}[kind_of(name, data)](data))
    if not any("k" in r for r in recs):
        for r in recs: r["est"] = 1
        guess(recs)
    return recs


def _clean(recs):
    """Only records with text t and finite numbers x / y / h / r: the PDF's packed data comes from the upload
    as it is, and the page draws these places into its SVG."""
    out = []
    for r in recs:
        try: r.update(t=str(r["t"]), **{k: float(r.get(k) or 0) for k in "xyhr"})
        except (KeyError, TypeError, ValueError): continue
        if all(math.isfinite(r[k]) for k in "xyhr"): out.append(r)
    return out


SOURCES = {
    "tags": "Drawing Studio data in the file: every value is labelled exactly.",
    "layout": "An older Drawing Studio sheet without labels: values read from the page text; title block, notes and "
              "colour legend found by their place on the sheet, tolerances matched to the nearest value. "
              "Export the sheet again (or upload its SVG / DXF) for exact views and axes.",
    "text": "Not a Drawing Studio sheet: every text read from the page, and the ones that look like dimensions listed "
            "in Dimensions. Views, axes and table fields are not known.",
}


def source(recs):
    """How read() understood the file: tags, layout or text (keys of SOURCES)."""
    if not any(r.get("est") for r in recs): return "tags"
    return "layout" if any(r.get("k") == "title block" for r in recs) else "text"


def _svg(data):
    if re.search(rb"<!(DOCTYPE|ENTITY)", data, re.I):   # the whole file: a long comment can push it past any prefix   # no entity expansion from an uploaded file
        raise SheetError("SVG files with a DOCTYPE or entities are not accepted")
    try: root = ET.fromstring(data)
    except ET.ParseError as e: raise SheetError(f"Not a valid SVG: {e}")
    vb = (root.get("viewBox") or "").replace(",", " ").split()
    H = float(vb[3]) if len(vb) == 4 else float(re.sub(r"[^\d.]", "", root.get("height", "0")) or 0)
    out = []
    for el in root.iter():
        if not el.tag.endswith("text"): continue
        t = "".join(el.itertext()).strip()
        if not t: continue
        rot = re.search(r"rotate\(\s*(-?[\d.]+)", el.get("transform", ""))
        rec = {"t": t, "x": _num(el.get("x")), "y": round(H - _num(el.get("y")), 2), "h": _num(el.get("font-size")),
               "r": -float(rot.group(1)) if rot else 0.0}
        try: tag = json.loads(el.get("data-tag") or "{}")
        except ValueError: tag = None
        out.append({**tag, **rec} if isinstance(tag, dict) else rec)   # a tag never replaces what the file draws
    return out


def _dxf(data):
    import ezdxf, os, tempfile
    with tempfile.NamedTemporaryFile(suffix=".dxf", delete=False) as f: f.write(data)   # readfile: line ends, code page, binary DXF
    try: doc = ezdxf.readfile(f.name)
    except Exception as e: raise SheetError(f"Not a valid DXF: {e}")
    finally: os.unlink(f.name)
    out = []
    for e in doc.modelspace().query("TEXT MTEXT"):
        t = (e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text).strip()
        if not t: continue
        p = e.dxf.insert if e.dxftype() == "MTEXT" else e.get_placement()[1]
        rec = {"t": t, "x": round(p.x, 2), "y": round(p.y, 2), "h": round(e.dxf.get("char_height" if e.dxftype() == "MTEXT" else "height", 0) or 0, 2),
               "r": round(e.dxf.get("rotation", 0) or 0, 1)}
        if e.has_xdata(XDATA_APP):
            try: tag = json.loads(next(v for c, v in e.get_xdata(XDATA_APP) if c == 1000))
            except (ValueError, StopIteration): tag = None
            if isinstance(tag, dict):
                if tag.get("cont"): continue   # the rest of a text cut round drafting symbols (drawing.text_runs)
                rec = {**tag, **rec, **({"t": tag["t"]} if isinstance(tag.get("t"), str) else {})}   # its whole text
        out.append(rec)
    return out


NO_TEXT = ("This PDF has no text that can be read (scanned, printed to PDF, or with embedded CID fonts). "
           "Upload the sheet's SVG or DXF instead, or export the PDF again from Drawing Studio.")


def _pdf(data):
    """The texts and tags Drawing Studio packed into the PDF; for a PDF without them (an export from before
    the tags, or another program's) the texts read from its pages, each marked est (see source())."""
    tagged = _pdf_data(data)
    if tagged is not None: return tagged
    recs = _pdf_text(data)
    if not recs: raise SheetError(NO_TEXT)
    return recs


def _pdf_data(data):
    """The packed records, or None when the PDF has none. Looks at every copy (an incremental save appends a
    new info dictionary: the last one wins), in plain, line-wrapped, hex or UTF-16 strings."""
    key = PDF_KEY.encode(); hits = []
    flat = re.sub(rb"\\\r?\n", b"", data)   # a long literal string may be wrapped with backslash-newline
    for m in re.finditer(rb"<([0-9A-Fa-f\s]{40,})>", data):   # a hex string, maybe UTF-16 (FE FF ...)
        try: b = bytes.fromhex(m.group(1).decode())
        except ValueError: continue
        b = b[2:].decode("utf-16-be", "ignore").encode() if b[:2] == b"\xfe\xff" else b
        if key in b: flat += b" " + b
    hits = re.findall(re.escape(key) + rb"([A-Za-z0-9+/=]+)", flat)
    if not hits: return None
    err = None
    for h in reversed(hits):
        try:
            z = zlib.decompressobj(); raw = z.decompress(base64.b64decode(h), MAX_DATA)
            if z.unconsumed_tail: raise SheetError("The PDF's sheet data is too large")
            recs = json.loads(raw)
            if isinstance(recs, list) and all(isinstance(r, dict) and "t" in r for r in recs): return recs
        except (ValueError, zlib.error) as e: err = e
    raise SheetError(f"The PDF's Drawing Studio data is damaged ({err}). Upload the sheet's SVG or DXF instead.")


PT = 25.4 / 72   # PDF points -> mm
TOKEN = re.compile(rb"\((?:\\.|[^\\()]|\((?:\\.|[^\\()])*\))*\)|<[0-9A-Fa-f\s]*>|/[^\s/<>\[\]()]+|[-+]?\d*\.\d+|[-+]?\d+|[\[\]]|[A-Za-z'\"*]+", re.S)
ESC = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}


def _streams(data):
    """Decoded content streams (Flate / ASCII85 / none), images and fonts skipped, at most MAX_DATA in all."""
    total = 0
    for m in re.finditer(rb"<<((?:[^<>]|<<[^<>]*>>|<[^<>]*>)*)>>\s*stream\r?\n", data):
        d = m.group(1)
        if re.search(rb"/Subtype\s*/(Image|Type1C|CIDFontType0C|OpenType|Form)|/Length[123]\b", d): continue
        end = data.find(b"endstream", m.end())
        if end < 0: continue
        raw = data[m.end():end]
        try:
            for f in re.findall(rb"/(ASCII85Decode|A85|FlateDecode|Fl|\w+Decode)\b", d):
                if f in (b"ASCII85Decode", b"A85"):
                    raw = re.sub(rb"\s", b"", raw); raw = raw[2:] if raw.startswith(b"<~") else raw
                    raw = base64.a85decode(raw[:-2] if raw.endswith(b"~>") else raw)
                elif f in (b"FlateDecode", b"Fl"):
                    z = zlib.decompressobj(); raw = z.decompress(raw, MAX_DATA - total)
                else: raw = None; break   # LZW, DCT ...: not page text from a CAD export
        except (ValueError, zlib.error): continue
        if raw and b"BT" in raw:
            total += len(raw); yield raw
        if total >= MAX_DATA: return


def _str(tok):
    """A PDF string token -> text (WinAnsi, the encoding of the standard fonts reportlab writes)."""
    if tok[:1] == b"<":
        b = bytes.fromhex(re.sub(rb"\s", b"", tok[1:-1]).decode() + ("0" if len(re.sub(rb"\s", b"", tok[1:-1])) % 2 else ""))
    else:
        b = re.sub(rb"\\([0-7]{1,3}|.)", lambda m: bytes([int(m.group(1), 8) & 255]) if m.group(1)[:1].isdigit() else ESC.get(m.group(1), m.group(1)),
                   tok[1:-1], flags=re.S)
    return b.decode("cp1252", "replace")


def _mul(a, b):
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3], a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


def _pdf_text(data):
    """Texts drawn on the PDF's pages with their place (mm, y up), size and angle: a small content-stream
    interpreter for q / Q / cm and the text operators.
    # shortcut: one glyph = one byte (simple fonts); CID-font text comes out unreadable and is dropped, use a PDF library if that is ever needed."""
    out = []
    for st in _streams(data):
        ctm, stack, tm, lm, size, lead, ops = (1, 0, 0, 1, 0, 0), [], None, None, 0.0, 0.0, []
        def show(t):
            if not t.strip(): return
            m = _mul((size, 0, 0, size, 0, 0), _mul(tm, ctm)); sc = math.hypot(m[2], m[3])
            out.append({"t": t.strip(), "x": round(m[4] * PT, 2), "y": round(m[5] * PT, 2), "h": round(sc * PT, 2),
                        "r": round(math.degrees(math.atan2(m[1], m[0])), 1), "est": 1})
        for tok in TOKEN.findall(st):
            c = tok[:1]
            if c in b"(<" or c == b"/" or c == b"[" or c == b"]" or c[0] in b"+-.0123456789":
                ops.append(tok); continue
            n = lambda k: [float(x) for x in ops[-k:]] if len(ops) >= k else [0.0] * k
            try:
                if tok == b"q": stack.append(ctm)
                elif tok == b"Q": ctm = stack.pop() if stack else ctm
                elif tok == b"cm": ctm = _mul(tuple(n(6)), ctm)
                elif tok == b"BT": tm = lm = (1, 0, 0, 1, 0, 0)
                elif tok == b"Tf": size = n(1)[0]
                elif tok == b"TL": lead = n(1)[0]
                elif tok == b"Tm": tm = lm = tuple(n(6))
                elif tok in (b"Td", b"TD"):
                    dx, dy = n(2); lm = tm = _mul((1, 0, 0, 1, dx, dy), lm)
                    if tok == b"TD": lead = -dy
                elif tok == b"T*": lm = tm = _mul((1, 0, 0, 1, 0, -lead), lm)
                elif tok in (b"Tj", b"'", b'"') and tm is not None:
                    if tok != b"Tj": lm = tm = _mul((1, 0, 0, 1, 0, -lead), lm)
                    s_ = [o for o in ops if o[:1] in b"(<"]
                    if s_: show(_str(s_[-1]))
                elif tok == b"TJ" and tm is not None:
                    i = max(k for k, o in enumerate(ops) if o == b"[") if b"[" in ops else len(ops)
                    parts = []
                    for o in ops[i:]:   # a big negative kern is a word gap
                        if o[:1] in b"(<": parts.append(_str(o))
                        elif o[:1] not in b"[]" and float(o) < -200: parts.append(" ")
                    show("".join(parts))
            except (ValueError, IndexError): pass
            ops = []
        if len(out) > 200_000: break
    good = sum(ch.isprintable() and ch != "\ufffd" for r in out for ch in r["t"])
    return out if out and good >= .8 * sum(len(r["t"]) for r in out) else []


def _num(s):
    m = re.search(r"-?\d+(?:\.\d+)?", s or "")
    return round(float(m.group()), 2) if m else 0.0


# --- layout of an untagged sheet ------------------------------------------------------------------------
_REF = []


def _title_ref():
    """(x, y, anchor, tags) of every title-block field, from drawing.title_block itself (so it never drifts)."""
    if not _REF:
        from drawing import Sheet, title_block
        m = dict.fromkeys(("pos", "description", "quantity", "material", "heat", "tool_number", "tool_type", "dl", "sheet_no",
                           "date", "drawn_by", "drawn_2d", "checked_by", "approved_by", "file_name", "company"), "X")
        sh = Sheet(); title_block(sh, {**m, "revisions": [], "general_tol": []}, "1:1")
        _REF.extend((it[1], it[2], it[5], sh.tags[n]) for n, it in enumerate(sh.items) if it[0] == "T" and sh.tags.get(n, {}).get("f"))
    return _REF


def _width(t, h):
    from reportlab.pdfbase.pdfmetrics import stringWidth
    return stringWidth(t, "Helvetica", h)


def guess(recs):
    """Tags for an untagged sheet. A Drawing Studio sheet (it has METRIC MOLD DESIGN) gets its title-block fields
    by place, NOTES and colour legend rows by column; on any sheet, a dimension value gets the small +/- texts
    stacked after it as its tolerance (k = dimension, one g each).
    A PDF gives where a text starts, SVG / DXF its anchor: a place matches as start, middle or end."""
    if any(r["t"] == "METRIC MOLD DESIGN" for r in recs):
        for r in recs:
            if abs(r["r"]) > 1: continue
            w = _width(r["t"], r["h"])
            for ax, ay, anc, tag in _title_ref():
                if abs(r["y"] - ay) < .7 and min(abs(cx - ax) for cx in (r["x"], r["x"] + w / 2, r["x"] + w)) < .8:
                    r.update(tag); break
        for head, kind in (("NOTES:", "note"), ("COLOUR TOLERANCES", "colour legend")):
            h = next((r for r in recs if r["t"].startswith(head) and "k" not in r), None)
            if not h: continue
            h.update(k=kind, p="header"); y = h["y"]
            for r in sorted((r for r in recs if abs(r["x"] - h["x"]) < .6 and r["y"] < h["y"] and "k" not in r), key=lambda r: -r["y"]):
                if y - r["y"] > 8: break   # a gap: the column ended
                r["k"] = kind; y = r["y"]
    tol = re.compile(r"^(?:[+-]\d*\.?\d+|0)$")
    small = [r for r in recs if "k" not in r and tol.match(r["t"]) and r["h"] < 2.45]   # stacked tolerances print at 2.4 mm or less, values at 2.5 or more
    g = 10000
    for r in recs:
        if "k" in r or not _is_dim(r["t"]) or r["h"] < 2.45 and tol.match(r["t"]): continue
        a = math.radians(r["r"]); c, s_ = math.cos(a), math.sin(a); w = _width(r["t"], r["h"])
        near = []
        for t in small:
            if t.get("g") or t["h"] >= r["h"]: continue
            du, dv = (t["x"] - r["x"]) * c + (t["y"] - r["y"]) * s_, -(t["x"] - r["x"]) * s_ + (t["y"] - r["y"]) * c
            if -1 < du < w + 4 and abs(dv) < r["h"] * 1.3: near.append((dv, t))
        g += 1; r.update(k="dimension", p="value", g=g)
        if len(near) >= 2:
            near.sort(key=lambda x: -x[0]); near[0][1].update(k="dimension", p="upper", g=g); near[-1][1].update(k="dimension", p="lower", g=g)
            uv = lambda x: ((x["x"] - r["x"]) * c + (x["y"] - r["y"]) * s_, -(x["x"] - r["x"]) * s_ + (x["y"] - r["y"]) * c)
            stars = [(uv(x)[0], id(x), x) for x in recs if x["t"] == "*" and "k" not in x and abs(uv(x)[1]) < 1 and 0 < uv(x)[0] < w + 15]
            if stars: min(stars)[2].update(k="dimension", p="star", g=g)   # on the value's baseline, just after its stack
    return recs


def _is_dim(t):
    """Reads as a dimension and has a decimal point or a feature sign (so 01, dates and counts are not taken)."""
    return parse_dim(t) is not None and ("." in t or t[:1] in "ØR" or t.startswith("CH") or "°" in t)


# --- values -----------------------------------------------------------------------------------------------
NUM = r"[-+]?\d*\.?\d+"
DIM = re.compile(rf"^(?:(?P<n>\d+)\s*[×x]\s*)?(?P<sym>Ø|R|CH\s*)?(?P<v>{NUM})(?![\d.])(?P<deg>°)?(?P<rest>.*)$")


def parse_dim(text):
    """Printed dimension text -> {count, feature, nominal, pm, note} or None when it is no dimension.
    '2×Ø8.000', 'R1.500 (TYP)', 'CH 0.500×45°', '12.000 (CEN) (2x) ±0.02', '45.0°', '-3.200 (INT)'."""
    m = DIM.match(text.strip())
    if not m: return None
    rest = m["rest"]; pm = re.search(rf"±\s*({NUM})", rest)
    if pm: rest = rest.replace(pm.group(0), "")
    n = m["n"] or (re.search(r"\((\d+)x\)", rest) or [None, None])[1]
    sym = (m["sym"] or "").strip()
    feature = {"Ø": "Hole Ø", "R": "Radius", "CH": "Chamfer"}.get(sym) or ("Angle" if m["deg"] else "Length")
    if sym == "CH" and "45°" in rest: rest = rest.replace("×45°", "").replace("x45°", "")
    return {"count": int(n) if n else 1, "feature": feature, "nominal": float(m["v"]), "pm": float(pm.group(1)) if pm else None,
            "note": " ".join(re.findall(r"\(([A-Z]+)\)", rest)) or rest.strip(" *")}


def _tol(t):
    try: v = float(t)
    except ValueError: return None
    return v if math.isfinite(v) else None   # 'nan' / 'inf' texts: no tolerance, and JSON-safe


KIND_NAME = {"ordinate": "Ordinate", "callout": "Callout", "custom": "Custom (3D)", "dimension": "Dimension"}
LEGEND = re.compile(r"^(?P<name>.+?) \((?P<nx>\d+)\)\s+(?P<area>.+?):\s+(?P<tol>.+?)(?:\s{2,}(?P<remark>.+))?$")


def tables(recs, kind=""):
    """Workbook sheets [(name, header, rows)] from read(): Read from first, then the sheets that have rows, All text last."""
    src = source(recs)
    out = [("Read from", ["Item", "Value"], [["File type", kind.upper()], ["Method", src], ["How it was read", SOURCES[src]],
                                             ["Texts", len(recs)]])]
    # Dimensions: one row per measurement label (its value, tolerance stack, steel mark and note line)
    labels, order = {}, []
    for r in recs:
        if r.get("k") in KIND_NAME and "g" in r:
            if r["g"] not in labels: labels[r["g"]] = []; order.append(r["g"])
            labels[r["g"]].append(r)
    rows = []
    for g in order:
        parts = {r.get("p", "value"): r for r in labels[g]}; v = parts.get("value") or labels[g][0]
        d = parse_dim(v["t"]) or {"count": 1, "feature": "", "nominal": None, "pm": None, "note": v["t"]}
        note = " ".join(x for x in (d["note"], parts["note"]["t"] if "note" in parts else "") if x)
        up, lo = (_tol(parts[k]["t"]) if k in parts else None for k in ("upper", "lower"))
        if d["pm"] is not None: up, lo = d["pm"], -d["pm"]
        rows.append([KIND_NAME[v["k"]], v.get("v", ""), v.get("a", "") or v.get("f", ""), d["feature"], d["count"], d["nominal"],
                     up, lo, "YES" if "star" in parts or "*" in v["t"] else "", note, v["t"], v["x"], v["y"]])
    if not labels:   # no labels at all: every free text that reads as a dimension
        for r in recs:
            d = parse_dim(r["t"]) if "k" not in r and _is_dim(r["t"]) else None
            if d: rows.append(["", "", "", d["feature"], d["count"], d["nominal"], d["pm"], -d["pm"] if d["pm"] else None, "", d["note"], r["t"], r["x"], r["y"]])
    out.append(("Dimensions", ["Type", "View", "Axis / ID", "Feature", "Count", "Nominal (mm or °)", "Upper tol", "Lower tol",
                               "Steel stock", "Note", "Printed text", "Sheet X (mm)", "Sheet Y (mm)"], rows))

    def field_rows(kind):
        cut = lambda r: r["t"][len(r["pre"].strip()):].strip() if r.get("pre") and r["t"].startswith(r["pre"].strip()) else r["t"]
        return [[r["f"], cut(r)] for r in recs if r.get("k") == kind and r.get("f")]
    out.append(("Title block", ["Field", "Value"], field_rows("title block")))
    for kind, name, cols in (("revision", "Revisions", ("Date", "Rev", "Change description", "Drawn by", "Checked by", "Approved by")),
                             ("general tolerance", "General tolerance", ("Places", "Tolerance"))):
        grid = {}
        for r in recs:
            if r.get("k") == kind and r.get("f") in cols: grid.setdefault(r.get("row", 0), {})[r["f"]] = r["t"]
        out.append((name, list(cols), [[grid[i].get(c, "") for c in cols] for i in sorted(grid)]))
    out.append(("Notes", ["No.", "Note"], [[i + 1, r["t"]] for i, r in enumerate(x for x in recs if x.get("k") == "note" and x.get("p") != "header")]))
    leg = []
    for r in recs:
        if r.get("k") == "colour legend" and r.get("p") != "header":
            m = LEGEND.match(r["t"]); leg.append([m["name"], int(m["nx"]), m["area"], m["tol"], m["remark"] or ""] if m else [r["t"], "", "", "", ""])
    out.append(("Colour legend", ["Colour", "NX code", "Applicable area", "Tolerance", "Remark"], leg))
    out.append(("Engraving", ["Field", "Value"], field_rows("engraving")))
    other = [[r.get("k", ""), r.get("v", ""), r["t"], r["x"], r["y"]] for r in recs
             if r.get("k") in ("view title", "section mark", "detail mark", "colour tag", "datum", "custom flag", "gdt")]
    out.append(("Views & marks", ["Kind", "View", "Text", "Sheet X (mm)", "Sheet Y (mm)"], other))
    out = [t for t in out if t[2]]
    out.append(("All text", ["Text", "Kind", "View", "Axis", "Field", "Part", "Label", "Sheet X (mm)", "Sheet Y (mm)", "Height (mm)", "Rotation (°)"],
                [[r["t"], r.get("k", ""), r.get("v", ""), r.get("a", ""), r.get("f", ""), r.get("p", ""), r.get("g", ""), r["x"], r["y"], r["h"], r["r"]] for r in recs]))
    return out
