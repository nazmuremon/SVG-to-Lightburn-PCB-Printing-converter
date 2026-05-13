$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$appExe = Join-Path $root "dist\UniversalPCBToLightBurn.exe"
$installerPy = Join-Path $root "setup_installer.py"
$installerExe = Join-Path $root "dist\UniversalPCBToLightBurn_Setup.exe"

if (-not (Test-Path -LiteralPath $appExe)) {
    throw "Missing app exe: $appExe"
}

if (-not (Test-Path -LiteralPath $installerPy)) {
    throw "Missing installer source: $installerPy"
}

Remove-Item -LiteralPath $installerExe -Force -ErrorAction SilentlyContinue

python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --specpath "$root\build" `
    --name UniversalPCBToLightBurn_Setup `
    --add-binary "$appExe;." `
    "$installerPy"

if (-not (Test-Path -LiteralPath $installerExe)) {
    throw "Installer was not created: $installerExe"
}

Write-Host "Created installer: $installerExe"
