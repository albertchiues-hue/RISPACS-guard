param(
    [string]$JdkDir = 'C:\Shared\jdk1.6.0_02',
    [string]$JreRtJar = 'C:\Program Files (x86)\Java\j2re1.4.2_19\lib\rt.jar'
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$srcFile = Join-Path $root 'java\risbridge\RisBridgeAgent.java'
$buildDir = Join-Path $root 'build'
$distDir = Join-Path $root 'dist'
$jarPath = Join-Path $distDir 'RisBridgeAgent.jar'

$javac = Join-Path $JdkDir 'bin\javac.exe'
$jarExe = Join-Path $JdkDir 'bin\jar.exe'

if (-not (Test-Path -LiteralPath $javac)) {
    throw "找不到 javac.exe: $javac"
}
if (-not (Test-Path -LiteralPath $jarExe)) {
    throw "找不到 jar.exe: $jarExe"
}
if (-not (Test-Path -LiteralPath $JreRtJar)) {
    throw "找不到 JRE 1.4.2 rt.jar: $JreRtJar"
}

if (Test-Path -LiteralPath $buildDir) {
    Remove-Item -LiteralPath $buildDir -Recurse -Force
}
New-Item -ItemType Directory -Path $buildDir -Force | Out-Null
New-Item -ItemType Directory -Path $distDir -Force | Out-Null

Write-Host "[1/3] Compiling RisBridgeAgent.java (target 1.4)..."
& $javac -encoding UTF-8 -source 1.4 -target 1.4 -bootclasspath $JreRtJar -d $buildDir $srcFile
if ($LASTEXITCODE -ne 0) {
    throw "javac 編譯失敗 (exit $LASTEXITCODE)"
}

$mainClass = Join-Path $buildDir 'risbridge\RisBridgeAgent.class'
if (-not (Test-Path -LiteralPath $mainClass)) {
    throw "編譯後找不到 $mainClass"
}

$hdr = [System.IO.File]::ReadAllBytes($mainClass)
$majorVer = ([int]$hdr[6] -shl 8) -bor [int]$hdr[7]
Write-Host "[2/3] Class major version = $majorVer (expected 48 for Java 1.4)"
if ($majorVer -ne 48) {
    throw "Class 版本不符：預期 48 (Java 1.4)，實際 $majorVer"
}

Write-Host "[3/3] Packaging $jarPath..."
if (Test-Path -LiteralPath $jarPath) {
    Remove-Item -LiteralPath $jarPath -Force
}
& $jarExe cf $jarPath -C $buildDir .
if ($LASTEXITCODE -ne 0) {
    throw "jar 打包失敗 (exit $LASTEXITCODE)"
}

Write-Host "[OK] Built $jarPath ($((Get-Item $jarPath).Length) bytes)"
