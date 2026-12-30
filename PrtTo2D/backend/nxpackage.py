"""The sheet as an NX drawing (<part>_dwg.prt, with real dimensions on the 3D part when the upload was that one NX part), which only Siemens NX can write: made here when this PC has NX (draw),
else as a ZIP to run on one that has (build). nx_sheet.py does the drawing, inside NX."""
import io, json, os, re, shutil, subprocess, threading, zipfile
from pathlib import Path

JOURNAL = Path(__file__).with_name("nx_sheet.py")
TIMEOUT = 1800   # s
LOCK = threading.Lock()   # one NX at a time: each run holds a licence and much memory
RUN = r"""@echo off
setlocal
title NX drawing
if not defined UGII_BASE_DIR goto nonx
set "RUNNER=%UGII_BASE_DIR%\NXBIN\run_journal.exe"
if not exist "%RUNNER%" goto nonx
if not exist "%~dp0nx_sheet.py" goto unzip
echo NX is making the drawing. This can take a few minutes...
"%RUNNER%" "%~dp0nx_sheet.py" -args "%~dp0sheet.json" "%~dp0drawing_dwg.prt" MODEL
echo.
if not exist "%~dp0drawing_dwg.prt" goto failed
echo The drawing is drawing_dwg.prt, next to this file.
start "" "%~dp0."
goto end
:nonx
echo NX was not found: UGII_BASE_DIR does not point to its folder.
goto end
:unzip
echo Extract the whole ZIP first, then run this file again.
goto end
:failed
echo NX made no drawing. The lines above say why.
:end
if not defined NO_PAUSE pause
"""

def runner():
    """NX's run_journal.exe on this PC (UGII_BASE_DIR is set by the NX installer), or None."""
    exe = Path(os.environ.get("UGII_BASE_DIR") or "nowhere", "NXBIN", "run_journal.exe")
    return exe if exe.is_file() else None

def _run(folder, sheet, out, model=None):
    with open(folder / "nx.log", "wb") as log:   # a file, not a pipe: a process NX leaves running would hold a pipe open
        subprocess.run([str(runner()), str(JOURNAL), "-args", str(sheet), str(out), *([str(model)] if model else [])], stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                       timeout=TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

def linkable(sheet, model):
    """The 3D part's file when this sheet can have real NX dimensions on it: kept from the upload, and a sheet from a reference drawing."""
    return model if model and Path(model).is_file() and json.loads(Path(sheet).read_text(encoding="utf-8")).get("views") else None

def draw(sheet, part, folder, model=None):
    """Have NX draw sheet (Sheet.nx's JSON file) in folder (new). -> (file to download, the journal's report, True when it asks for a check).
    The file is <part>_dwg.prt or, when its dimensions are linked to the 3D part `model`, a ZIP of the two: NX finds the part beside the drawing."""
    folder.mkdir(); out = folder / f"{safe(part)}_dwg.prt"; model = linkable(sheet, model)
    if model: model = shutil.copy(model, folder)
    with LOCK:
        try: _run(folder, sheet, out, model)
        except subprocess.TimeoutExpired: raise ValueError(f"NX did not finish in {TIMEOUT // 60} minutes")
    # The journal's own lines: "[1/1] OK  x_dwg.prt  278 texts ..." and the indented problems before it; not a traceback's
    log = (folder / "nx.log").read_text(encoding="utf-8", errors="replace")
    lines = [re.sub(r"^\[1/1\] ", "", l).strip() for l in log.splitlines() if re.match(r"\[1/1\]|    .*\(\d+ x\)$", l)]
    if not out.is_file(): raise ValueError(" ".join(lines)[:600] or "NX stopped before it made a drawing; check that NX starts on this PC")
    if model:
        pack = folder / f"{safe(part)}_dwg.zip"
        with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED) as z: z.write(out, out.name); z.write(model, Path(model).name)
        out = pack
    return out, " · ".join(lines), not any(l.startswith("OK") for l in lines)

def safe(part): return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", part)

def build(sheet, part, model=None):
    """The ZIP that makes the drawing on another PC."""
    model = linkable(sheet, model); name = Path(model).name if model else ""
    b = io.BytesIO(); run = RUN.replace(" MODEL", f' "%~dp0{name.replace("%", "%%")}"' if model else "").replace("drawing_dwg.prt", f"{safe(part).replace('%', '%%')}_dwg.prt").replace("\n", "\r\n")
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(sheet, "sheet.json"); z.write(JOURNAL, "nx_sheet.py"); z.writestr("MAKE_DRAWING.cmd", run)
        if model: z.write(model, name)
    return b.getvalue()
