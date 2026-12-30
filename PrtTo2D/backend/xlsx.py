"""Minimal .xlsx writer (stdlib zipfile): sheets of text and number cells, a bold frozen header row,
columns sized to their content. Enough for a data export that Excel, LibreOffice and Google Sheets open.
# shortcut: no formulas, dates or merged cells; use openpyxl if a sheet ever needs them."""
import io, math, re, zipfile
from xml.sax.saxutils import escape

_QUOT = {'"': "&quot;"}   # escape() leaves quotes alone; a sheet name sits in an attribute
_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")   # control characters XML 1.0 does not allow


def _col(i):
    s = ""
    while True:
        i, r = divmod(i, 26); s = chr(65 + r) + s
        if i == 0: return s
        i -= 1


def _cell(ref, v, style):
    st = f' s="{style}"' if style else ""
    if isinstance(v, bool) or v is None or v == "" or isinstance(v, float) and not math.isfinite(v): return f'<c r="{ref}"{st}/>' if style else ""
    if isinstance(v, (int, float)): return f'<c r="{ref}"{st}><v>{v!r}</v></c>'
    return f'<c r="{ref}"{st} t="inlineStr"><is><t xml:space="preserve">{escape(_BAD.sub("", str(v)))}</t></is></c>'


def _sheet(header, rows):
    widths = [min(max([len(str(h))] + [len(str(r[i])) for r in rows if i < len(r) and r[i] is not None]) + 2, 60) for i, h in enumerate(header)]
    cols = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths))
    body = "".join(f'<row r="{n + 1}">' + "".join(_cell(f"{_col(i)}{n + 1}", v, 1 if n == 0 else 0) for i, v in enumerate(r)) + "</row>"
                   for n, r in enumerate([header] + rows))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
            f'<cols>{cols}</cols><sheetData>{body}</sheetData></worksheet>')


def workbook(sheets):
    """sheets: [(name, header, rows)] -> .xlsx bytes. Names are cut to Excel's 31 characters and made unique
    (Excel compares them ignoring case and refuses a workbook with two the same)."""
    names = []
    for n, _, _ in sheets:
        n = base = re.sub(r"[\[\]:*?/\\]", "-", n).strip("'")[:31] or "Sheet"; k = 1
        while n.lower() in (x.lower() for x in names): k += 1; n = f"{base[:30 - len(str(k))]}~{k}"
        names.append(n)
    ct = "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(len(sheets)))
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>' + ct + "</Types>",
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
            + "".join(f'<sheet name="{escape(n, _QUOT)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, n in enumerate(names)) + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>' for i in range(len(sheets)))
            + f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>'
            '<cellXfs count="2"><xf fontId="0"/><xf fontId="1" applyFont="1"/></cellXfs></styleSheet>',
    }
    for i, (_, header, rows) in enumerate(sheets): files[f"xl/worksheets/sheet{i + 1}.xml"] = _sheet(header, rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items(): z.writestr(name, text)
    return buf.getvalue()
