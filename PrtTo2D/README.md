# PRT to 2D

Reads Siemens NX `.prt` parts **without NX** and draws a colour-toleranced 2D mold drawing: SVG, DXF and PDF.
The sheet generator and page are a copy of Drawing Studio's (branch `nx-drawing-engine`, commit d0ad2ce plus its uncommitted changes on 29 Dec 2026); the `.prt` reader is new.

## Start

Double-click `PRT to 2D.cmd`. Keep its window open while you use the app; closing it stops the app.

Needs Python 3.12 and Bun. The first run installs the Python packages into `~/.prt-to-2d` and builds the page. The browser then opens http://localhost:8010:
choose a `.prt` (or a `.zip` of them, or a STEP file), pick a tolerance mode and press **Generate 2D drawing**.

## How a .prt is read

| File | Does |
| --- | --- |
| `backend/nxprt.py` | file directory, geometry streams, face-colour tables |
| `backend/xt.py` | the Parasolid XT data inside |
| `backend/xtsolid.py` | rebuilds the solid in OpenCascade |
| `backend/prt.py` | picks the displayed bodies, joins the colours, writes the warnings |

## Limits

- Tried on 11 parts from one tool. Files saved by other NX versions may be refused with a message.
- NX colour numbers are matched exactly to the colour table. A number with no rule gets no tolerance, and the page says so.
- An assembly file has no shape of its own: upload its parts. Parts in a ZIP are not placed in the assembly.
- Displayed bodies are recognised by their face count, so a small extra body may be a hidden one; the page warns.
- Only NX can write a `_dwg.prt`, so that output is a package to run on a PC with NX (below).

## Painting faces

**Paint faces** in the 3D view puts a colour of the tolerance table on the faces you click, and the sheet on show is redrawn with its tolerance. It is sent as
`paint` (face index -> colour key) in `POST /api/drawing`, saved in the browser per file, and never written into the uploaded part.

## Reference dimensions

On by default: **Reference dimensions** (`"reference": true` in `POST /api/drawing`) shows only the measurements the shop's own drawings show, each once.

- `backend/references.json` was read inside NX from nine parts and their finished drawings (3050, 3051, 3053, 3054, 3055, 3056, 5053, 5054, 5058): views, sections, 369 measurements with their
  places, decimals and tolerances, and the area labels. `backend/reference.py` picks the reference a part fits, turned or mirrored if need be.
- Every value is measured on the uploaded part. A measurement whose place the part does not have is left out, and the sheet says how many. On a similar part, one taken at the nearest corner
  instead (at most 0.6 mm away) is listed on the sheet after **CHECK**.
- Without **Reference dimensions** each size takes the tightest colour of the faces on its own level. Faces painted by hand win over the unpainted ones they are flush with, in both drawing types; hole diameters keep the hole table.
- With it, tolerances come from the colour table: the rule of the faces a size ends on, in the chosen mode. At one end the tightest colour counts, between two ends the looser one.
  Only colours marked **Functional area** print one. Where no such colour is measured (also hole diameters and "see 2D drawing" colours) the reference's own tolerance stays.
  Saving the colour table redraws the sheet on show. An NX file made earlier is not changed: press **PRT** again.
- A measurement between the same two levels is drawn once, also when the reference repeats it. Both stay when their tolerances differ.
- A part that fits no reference (under 60 % of its measurements), or a view or datum set by hand, gets the general drawing with **Hide repeats** on.

## Hiding repeated measurements

**Hide repeats** (`"repeats": false` in `POST /api/drawing`) dimensions each level once: the first view keeps it, and the other views, sections and details leave out
the same value on the same axis with the same tolerance. 0.000 stays beside the levels measured from it. A radius, chamfer or angle size already called out is not called out again; chamfers seen in several views get (TYP).

## NX drawing (`_dwg.prt`)

When the upload is one NX part and the sheet comes from a reference, the drawing has **real NX dimensions**: views and sections of the 3D part, and dimensions on
its edges that follow it, with their tolerances. It downloads as a ZIP with the drawing and the 3D part; keep the two in one folder, or NX cannot find the part.
Every dimension is compared with the app's value. One that NX cannot make, or that was changed by hand on the sheet, becomes a plain note and is named in the report.
Other sheets (STEP, a ZIP of parts, a part that fits no reference) are lines and notes, as are sizes measured in 3D.

After **Generate 2D drawing**, **PRT** has the NX on the app's PC make the sheet on show as `<part>_dwg.prt` and downloads it (`POST`, then `GET /api/nx-prt/{sid}/{stem}`).
It is the app's own sheet at 1:1, so text edits, moved labels, GD&T and measured dimensions are in it. `backend/nx_sheet.py` draws it inside NX: the lines are curves shown
in one view, every text is a note. Nothing in it is linked to the 3D part: after a change to the part, generate and press PRT again.
NX is found by `UGII_BASE_DIR`, which its installer sets. Without NX there, the button downloads a ZIP (`GET /api/nx-package/{sid}/{stem}`): extract it on a PC with NX and double-click `MAKE_DRAWING.cmd`.

`backend/nx_converter/` is the earlier converter, which made NX's own layout linked to the 3D part. The app no longer uses it.

## Tests

    cd tests; ~\.prt-to-2d\Scripts\python -m unittest discover
    cd frontend; bun test

Set `PRT_SAMPLES` to a folder of real, fully coloured `.prt` files to test those as well; with the nine reference parts in it, every measurement is compared with its drawing.

`training/` keeps the scripts that made `references.json`: `dump.py` and `dump2.py` run inside NX and read a part and its drawing, `convert.py` joins their output. They were written for
these nine pairs (the section lines are typed in by hand), so a new pair needs them adapted.
