param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$build = Join-Path $root 'build\portable'
New-Item -ItemType Directory -Force $build | Out-Null
# Build dependencies: pyinstaller, pywin32, pydantic (Windows Python).
& $Python -m PyInstaller --noconfirm --onefile --console --noupx --name KOMPAS-MCP `
    --paths (Join-Path $root 'src') --specpath $build --workpath $build `
    --distpath (Join-Path $root 'dist') --hidden-import win32com.client.makepy `
    (Join-Path $root 'run_server.py')
exit $LASTEXITCODE
