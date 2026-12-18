# Builds the engine sidecar with PyInstaller and copies it where Tauri expects it.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$engineDir = Join-Path $root 'engine'
$dist = Join-Path $engineDir 'dist'
$work = Join-Path $engineDir 'build'
$target = Join-Path $root 'src-tauri\binaries'

uv sync --directory $engineDir
if ($LASTEXITCODE -ne 0) { throw "uv sync failed ($LASTEXITCODE)" }

uv run --directory $engineDir pyinstaller engine.spec --noconfirm --distpath $dist --workpath $work
if ($LASTEXITCODE -ne 0) { throw "pyinstaller failed ($LASTEXITCODE)" }

New-Item -ItemType Directory -Force -Path $target | Out-Null
Copy-Item (Join-Path $dist 'engine.exe') (Join-Path $target 'engine-x86_64-pc-windows-msvc.exe') -Force
Write-Host "Engine built: $target\engine-x86_64-pc-windows-msvc.exe"
