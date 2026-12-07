param(
    [string]$JrePath = 'C:\Program Files (x86)\Java\j2re1.4.2_19'
)

$ErrorActionPreference = 'Stop'

$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($id)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "需要系統管理員權限才能修改 $JrePath\lib，請以系統管理員身分執行。"
}

$jarDst = Join-Path $JrePath 'lib\ext\RisBridgeAgent.jar'
$propPath = Join-Path $JrePath 'lib\accessibility.properties'
$bakPath = "$propPath.bak"
$targetClass = 'risbridge.RisBridgeAgent'

if (Test-Path -LiteralPath $jarDst) {
    Remove-Item -LiteralPath $jarDst -Force
    Write-Host "[OK] Removed $jarDst"
} else {
    Write-Host "[INFO] $jarDst not present"
}

if (Test-Path -LiteralPath $bakPath) {
    Copy-Item -LiteralPath $bakPath -Destination $propPath -Force
    Remove-Item -LiteralPath $bakPath -Force
    Write-Host "[OK] Restored $propPath from backup"
} elseif (Test-Path -LiteralPath $propPath) {
    $lines = Get-Content -LiteralPath $propPath -Encoding Default
    $kept = New-Object System.Collections.Generic.List[string]
    foreach ($ln in $lines) {
        if ($ln -match '^\s*assistive_technologies\s*=\s*(.*)$') {
            $items = @($Matches[1] -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_.Length -gt 0 -and $_ -ne $targetClass })
            if ($items.Count -gt 0) {
                $kept.Add("assistive_technologies=" + ($items -join ','))
            }
        } elseif ($ln.Trim().Length -gt 0) {
            $kept.Add($ln)
        }
    }
    if ($kept.Count -eq 0) {
        Remove-Item -LiteralPath $propPath -Force
        Write-Host "[OK] Removed $propPath"
    } else {
        [System.IO.File]::WriteAllLines($propPath, $kept.ToArray(), [System.Text.Encoding]::ASCII)
        Write-Host "[OK] Removed $targetClass from $propPath"
    }
}

$tmpState = Join-Path ([System.IO.Path]::GetTempPath()) 'infinitt_ris_bridge.json'
if (Test-Path -LiteralPath $tmpState) {
    Remove-Item -LiteralPath $tmpState -Force -ErrorAction SilentlyContinue
}

Write-Host "[OK] Uninstall complete. Restart Java RIS if it is currently running."
