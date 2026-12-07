param(
    [switch]$SkipPyInstaller
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$repoRoot = Split-Path -Parent $root
$buildDir = Join-Path $root 'build_installer'
$releaseDir = Join-Path $root 'release'
$pyDistWork = Join-Path $buildDir 'pyinstaller_work'
$pySpecDir = Join-Path $buildDir 'spec'

New-Item -ItemType Directory -Path $buildDir -Force | Out-Null
New-Item -ItemType Directory -Path $releaseDir -Force | Out-Null

# 1. Ensure RisBridgeAgent.jar is built
$jarPath = Join-Path $root 'dist\RisBridgeAgent.jar'
if (-not (Test-Path -LiteralPath $jarPath)) {
    Write-Host "[1/5] Building RisBridgeAgent.jar..."
    & (Join-Path $root 'Build-RisBridge.ps1')
} else {
    Write-Host "[1/5] Using existing RisBridgeAgent.jar ($((Get-Item $jarPath).Length) bytes)"
}

# 2. Ensure PyInstaller is installed
Write-Host "[2/5] Checking PyInstaller..."
$prevEap = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
python -m pip show pyinstaller >$null 2>&1
$hasPyInstaller = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = $prevEap
if (-not $hasPyInstaller) {
    Write-Host "Installing PyInstaller via pip..."
    $ErrorActionPreference = 'Continue'
    python -m pip install pyinstaller
    $pipExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($pipExit -ne 0) {
        throw "PyInstaller install failed (exit $pipExit)"
    }
}

# 3. Build standalone PacsRisGuard.exe
$guardExe = Join-Path $releaseDir 'PacsRisGuard.exe'
if (-not $SkipPyInstaller -or -not (Test-Path -LiteralPath $guardExe)) {
    Write-Host "[3/5] Bundling standalone PacsRisGuard.exe with PyInstaller..."
    $icoPath = Join-Path $root 'assets\app.ico'
    $selectorsPath = Join-Path $root 'ris_selectors.json'
    $assetsPath = Join-Path $root 'assets'
    $entryPy = Join-Path $root 'pacs_ris_guard.py'

    python -m PyInstaller `
        --noconfirm `
        --clean `
        --onefile `
        --windowed `
        --name PacsRisGuard `
        --icon "$icoPath" `
        --distpath "$releaseDir" `
        --workpath "$pyDistWork" `
        --specpath "$pySpecDir" `
        --paths "$repoRoot" `
        --paths "$root" `
        --hidden-import PIL.Image `
        --hidden-import PIL.ImageTk `
        --add-data "$selectorsPath;." `
        --add-data "$assetsPath;assets" `
        "$entryPy"

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed (exit $LASTEXITCODE)"
    }
}
if (-not (Test-Path -LiteralPath $guardExe)) {
    throw "Expected output missing: $guardExe"
}
Write-Host "[OK] Built $guardExe ($((Get-Item $guardExe).Length) bytes)"

# 4. Pack payload.zip for installer
Write-Host "[4/5] Packing payload.zip..."
$stageDir = Join-Path $buildDir 'payload_stage'
if (Test-Path -LiteralPath $stageDir) {
    Remove-Item -LiteralPath $stageDir -Recurse -Force
}
New-Item -ItemType Directory -Path (Join-Path $stageDir 'assets') -Force | Out-Null
Copy-Item -LiteralPath $guardExe -Destination (Join-Path $stageDir 'PacsRisGuard.exe') -Force
Copy-Item -LiteralPath $jarPath -Destination (Join-Path $stageDir 'RisBridgeAgent.jar') -Force
Copy-Item -LiteralPath (Join-Path $root 'ris_selectors.json') -Destination (Join-Path $stageDir 'ris_selectors.json') -Force
Copy-Item -Path (Join-Path $root 'assets\*') -Destination (Join-Path $stageDir 'assets') -Force

$payloadZip = Join-Path $buildDir 'payload.zip'
if (Test-Path -LiteralPath $payloadZip) {
    Remove-Item -LiteralPath $payloadZip -Force
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($stageDir, $payloadZip, [System.IO.Compression.CompressionLevel]::Optimal, $false)
Write-Host "[OK] Created $payloadZip ($((Get-Item $payloadZip).Length) bytes)"

# 5. Compile C# SetupWizard.cs -> PacsRisGuard-Setup.exe
Write-Host "[5/5] Compiling Rad Soon GUI Installer (PacsRisGuard-Setup.exe)..."
$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $csc)) {
    throw "csc.exe not found at $csc"
}
$fwDir = Split-Path -Parent $csc
$setupExe = Join-Path $releaseDir 'PacsRisGuard-Setup.exe'
$setupCs = Join-Path $root 'installer\SetupWizard.cs'
$manifest = Join-Path $root 'installer\setup.manifest'
$icoFile = Join-Path $root 'assets\app.ico'
$icon48 = Join-Path $root 'assets\icon48.png'

& $csc `
    /nologo `
    /target:winexe `
    /optimize+ `
    /platform:anycpu `
    /out:"$setupExe" `
    /win32icon:"$icoFile" `
    /win32manifest:"$manifest" `
    /reference:"$fwDir\System.IO.Compression.dll" `
    /reference:"$fwDir\System.IO.Compression.FileSystem.dll" `
    /resource:"$payloadZip,payload.zip" `
    /resource:"$icon48,icon48.png" `
    "$setupCs"

if ($LASTEXITCODE -ne 0) {
    throw "csc.exe failed (exit $LASTEXITCODE)"
}

Write-Host ""
Write-Host "[SUCCESS] Release binaries ready:"
Write-Host "  1. Standalone App : $guardExe ($((Get-Item $guardExe).Length) bytes)"
Write-Host "  2. GUI Installer  : $setupExe ($((Get-Item $setupExe).Length) bytes)"
