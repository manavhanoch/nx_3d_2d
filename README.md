# PRT to 2D

Turns a Siemens NX part (`.prt`) into a 2D mold drawing with colour tolerances. It runs on your own Windows PC, in your browser.

- Reads `.prt` files **without NX**. STEP files and a `.zip` of parts work too.
- Saves the drawing as SVG, DXF or PDF. On a PC with NX, also as an NX drawing with real dimensions.
- Takes the tolerances from the colours of the faces, using a colour table you can edit.

**[Download the ZIP](https://github.com/manavhanoch/nx_3d_2d/archive/refs/heads/main.zip)** · [Install](#install) · [Use](#use) · [Update](#update) · [Problems](#problems)

> This repo is private. If the download says "404", sign in to GitHub with an account that has access.

## Install

You need Windows 10 or 11, an internet connection for the first start, and about 1 GB of free disk space.

### 1. Install Python 3.12 and Bun (once per PC)

Open **PowerShell** from the Start menu and run these two commands, one at a time:

```powershell
winget install -e --id Python.Python.3.12
```

```powershell
winget install -e --id Oven-sh.Bun
```

Close PowerShell and open it again, then check that both are found:

```powershell
python --version
```

```powershell
bun --version
```

The first must say `Python 3.12.x`. No `winget`? Install them from [python.org](https://www.python.org/downloads/windows/) (choose 3.12 and tick **Add python.exe to PATH**) and [bun.sh](https://bun.sh).

### 2. Download the program

1. [Download the ZIP](https://github.com/manavhanoch/nx_3d_2d/archive/refs/heads/main.zip).
2. Right-click the ZIP and choose **Extract All**. Don't start the program from inside the ZIP.

Or, if you use Git:

```powershell
git clone https://github.com/manavhanoch/nx_3d_2d.git
```

### 3. Start it

Open the `PrtTo2D` folder and double-click **`PRT to 2D.cmd`**.

- **The first start takes several minutes**, because it downloads what the program needs. Later starts take a few seconds.
- Your browser opens http://localhost:8010 by itself.
- Keep the black window open while you work. Closing it stops the program.

If Windows shows "Windows protected your PC", choose **More info**, then **Run anyway**.

## Use

1. Choose your `.prt` file.
2. Pick the tolerance mode: **PROTO**, **NCT** or **CT**.
3. Press **Generate 2D drawing**.
4. Download it with **SVG**, **DXF**, **PDF** or **PRT**.

| To do this | Use |
| --- | --- |
| Show only the measurements the reference drawings show | **Reference dimensions** (on by default) |
| Change the tolerance of a colour | **Colour tolerances**. The drawing on screen updates when you save |
| Give a face another colour | **Paint faces** above the 3D view, then click the face |
| Move or change a text on the drawing | **Edit** above the drawing |
| Read a drawing into Excel | **Drawing to Excel** in the side menu |

### NX drawing (PRT button)

- **With NX on this PC:** the button makes the NX drawing and downloads it. For a single part that fits a reference drawing, you get a ZIP with the drawing and the 3D part. Keep both files in the same folder, or NX can't find the part.
- **Without NX:** you get a ZIP to take to a PC that has it. Extract it there and double-click `MAKE_DRAWING.cmd`.
- An NX drawing you already made doesn't change when you edit the colours. Press **PRT** again.

## Update

Close the program first. Your colour table is the file `PrtTo2D\backend\colours.json`: **copy it somewhere safe before you update**.

**With the ZIP:** download and extract it to a new folder, then put your `colours.json` back in `PrtTo2D\backend`.

**With Git:** in the `nx_3d_2d` folder, run

```powershell
git pull
```

Then delete the folder `PrtTo2D\frontend\dist`, so the page is built again at the next start. If Git says `colours.json` would be overwritten, move your copy out of the folder, run `git restore PrtTo2D/backend/colours.json`, pull again and put your copy back.

## Problems

| What you see | What to do |
| --- | --- |
| `python` or `bun` is not recognized | Do step 1 again, then open a new window. If typing `python` opens the Microsoft Store, turn off the `python.exe` entries under **Settings → Apps → Advanced app settings → App execution aliases** |
| "The Python packages could not be installed" | Check the internet connection and that `python --version` says 3.12. Then delete the folder `.prt-to-2d` in your user folder and start again |
| "The page could not be built" | Check the internet connection and `bun --version`, then start again |
| The browser shows nothing | Wait until the black window says `Uvicorn running`, then open http://localhost:8010 |
| An old version still shows | Close the black window, delete `PrtTo2D\frontend\dist`, start again and press Ctrl+F5 in the browser |
| A `.prt` is refused | It may come from an NX version that hasn't been tried. Export it from NX as STEP and use that |
| An assembly shows no part | Upload the parts themselves, one by one or in a ZIP |

To remove the program, delete its folder and the folder `.prt-to-2d` in your user folder.

## For developers

How files are read, how tolerances are chosen, the API and the tests: [PrtTo2D/README.md](PrtTo2D/README.md).
