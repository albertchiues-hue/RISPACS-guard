param(
    [string]$JrePath = 'C:\Program Files (x86)\Java\j2re1.4.2_19',
    [switch]$ReadOnly
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$jarSrc = Join-Path $root 'dist\RisBridgeAgent.jar'

if (-not (Test-Path -LiteralPath $JrePath)) {
    throw "找不到目標 JRE 資料夾: $JrePath"
}

if (-not (Test-Path -LiteralPath $jarSrc)) {
    $buildScript = Join-Path $root 'Build-RisBridge.ps1'
    if (Test-Path -LiteralPath $buildScript) {
        Write-Host "[INFO] dist\RisBridgeAgent.jar 不存在，先執行編譯..."
        & $buildScript -JreRtJar (Join-Path $JrePath 'lib\rt.jar')
    }
}
if (-not (Test-Path -LiteralPath $jarSrc)) {
    throw "找不到 RisBridgeAgent.jar: $jarSrc"
}

$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($id)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "需要系統管理員權限才能寫入 $JrePath\lib，請以系統管理員身分執行。"
}

$extDir = Join-Path $JrePath 'lib\ext'
$jarDst = Join-Path $extDir 'RisBridgeAgent.jar'
$propPath = Join-Path $JrePath 'lib\accessibility.properties'
$bakPath = "$propPath.bak"

Copy-Item -LiteralPath $jarSrc -Destination $jarDst -Force
Write-Host "[OK] Copied RisBridgeAgent.jar -> $jarDst"

$targetClass = 'risbridge.RisBridgeAgent'
$lines = @()
if (Test-Path -LiteralPath $propPath) {
    if (-not (Test-Path -LiteralPath $bakPath)) {
        Copy-Item -LiteralPath $propPath -Destination $bakPath -Force
        Write-Host "[OK] Backed up existing accessibility.properties -> $bakPath"
    }
    $lines = Get-Content -LiteralPath $propPath -Encoding Default
}

$newLines = New-Object System.Collections.Generic.List[string]
$foundAssistive = $false
foreach ($ln in $lines) {
    if ($ln -match '^\s*assistive_technologies\s*=\s*(.*)$') {
        $foundAssistive = $true
        $existing = $Matches[1].Trim()
        $items = @()
        if ($existing.Length -gt 0) {
            $items = $existing -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_.Length -gt 0 }
        }
        if ($items -notcontains $targetClass) {
            $items += $targetClass
        }
        $newLines.Add("assistive_technologies=" + ($items -join ','))
    } elseif ($ln -match '^\s*risbridge\.readOnly\s*=') {
        continue
    } else {
        $newLines.Add($ln)
    }
}

if (-not $foundAssistive) {
    $newLines.Add("assistive_technologies=$targetClass")
}

[System.IO.File]::WriteAllLines($propPath, $newLines.ToArray(), [System.Text.Encoding]::ASCII)
Write-Host "[OK] Updated $propPath"
if ($ReadOnly) {
    Write-Host "[INFO] 若需唯讀模式，請於 Java 啟動參數加上 -Drisbridge.readOnly=true"
}
Write-Host ""
Write-Host "安裝完成（僅套用於 $JrePath，不影響其他 JRE）。"
Write-Host "請重新啟動 Java 報告系統一次即可生效。"
