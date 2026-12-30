# Starts the converter at http://localhost:8010. The first run installs what it needs (Python 3.12 and Bun must be on the PC).
param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$venv = Join-Path $HOME '.prt-to-2d'   # not in this folder: Windows cannot load the geometry library from a very long path
$python = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path (Join-Path $venv 'ready'))) {
  python -m venv $venv
  & $python -m pip install -r requirements.txt
  if ($LASTEXITCODE) { throw 'The Python packages could not be installed.' }
  New-Item -ItemType File (Join-Path $venv 'ready') | Out-Null
}
if (-not (Test-Path frontend\dist\index.html)) {
  Push-Location frontend
  try { bun install --frozen-lockfile; bun run build } finally { Pop-Location }
  if (-not (Test-Path frontend\dist\index.html)) { throw 'The page could not be built.' }
}
if (-not $NoBrowser) {
  # Open the page once the server answers; when the app already runs, only open the page.
  $up = { try { (New-Object Net.Sockets.TcpClient('127.0.0.1', 8010)).Close(); $true } catch { $false } }
  if (& $up) { Start-Process http://localhost:8010; exit }
  Start-Job { for ($i = 0; $i -lt 120; $i++) { try { (New-Object Net.Sockets.TcpClient('127.0.0.1', 8010)).Close(); Start-Process http://localhost:8010; break } catch { Start-Sleep -Milliseconds 500 } } } | Out-Null
}
& $python -m uvicorn app:app --app-dir backend --port 8010
