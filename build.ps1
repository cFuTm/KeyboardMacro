$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$Python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
& $Python -m PyInstaller --noconfirm --onefile --windowed --name KeyboardMacro --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 run.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
