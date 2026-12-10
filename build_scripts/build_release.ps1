<#
.SYNOPSIS
Compila el ejecutable Windows (--onedir) de Ailand v3.1.0, empaqueta el ZIP portable,
compila el instalador Inno Setup si ISCC.exe esta disponible y genera SHA256SUMS.txt.
#>

param([switch]$SkipPyInstaller)

$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Py = "C:\Users\SoporteSemass\AppData\Local\Programs\Python\Python314\python.exe"
if (-not (Test-Path $Py)) {
    $Py = (Get-Command python).Source
}

$WorkDir = Join-Path $env:TEMP "Ailand_build"
$StageDir = Join-Path $env:TEMP "Ailand_stage"
$OutTempDir = Join-Path $env:TEMP "Ailand_out"
$DistDir = Join-Path $Root "dist"
$ReleaseDir = Join-Path $Root "release"
$AppDist = Join-Path $DistDir "Ailand"

Write-Host "[1/5] Verificando icono de marca..."
if (-not (Test-Path (Join-Path $Root "assets\ailand.ico"))) {
    & $Py (Join-Path $Root "build_scripts\make_icon.py")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null

if (-not $SkipPyInstaller) {
    Write-Host "[2/5] Compilando Ailand con PyInstaller (--onedir, workpath en TEMP)..."
    if (Test-Path $AppDist) { Remove-Item $AppDist -Recurse -Force }
    if (Test-Path $WorkDir) { Remove-Item $WorkDir -Recurse -Force }

    & $Py -m PyInstaller --noconfirm --clean `
        --workpath $WorkDir `
        --distpath $DistDir `
        (Join-Path $Root "build_scripts\Ailand.spec")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    Write-Host "[2/5] Reutilizando compilacion existente en dist\Ailand..."
    if (-not (Test-Path (Join-Path $AppDist "Ailand.exe"))) {
        throw "No existe $AppDist\Ailand.exe"
    }
}

Write-Host "[3/5] Generando paquete ZIP portable..."
$ZipPath = Join-Path $ReleaseDir "Ailand-3.1.0-Windows-Portable.zip"
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Compress-Archive -Path $AppDist -DestinationPath $ZipPath -CompressionLevel Optimal

Write-Host "[4/5] Buscando Inno Setup 6 (ISCC.exe)..."
$Iscc = $null
$CmdIscc = Get-Command iscc -ErrorAction SilentlyContinue
if ($CmdIscc) {
    $Iscc = $CmdIscc.Source
} else {
    foreach ($candidate in @(
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe"
    )) {
        if (Test-Path $candidate) {
            $Iscc = $candidate
            break
        }
    }
}

$SetupExe = Join-Path $ReleaseDir "Ailand-3.1.0-Setup.exe"
if ($Iscc) {
    if (Test-Path $SetupExe) { Remove-Item $SetupExe -Force }
    try {
        if (Test-Path $StageDir) { Remove-Item $StageDir -Recurse -Force }
        if (Test-Path $OutTempDir) { Remove-Item $OutTempDir -Recurse -Force }
        New-Item -ItemType Directory -Path $StageDir -Force | Out-Null
        New-Item -ItemType Directory -Path $OutTempDir -Force | Out-Null
        robocopy $AppDist $StageDir /MIR /NFL /NDL /NJH /NJS /NC /NS | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "Error robocopy staging ($LASTEXITCODE)" }
        & $Iscc "/O$OutTempDir" "/DAppDistDir=$StageDir" (Join-Path $Root "build_scripts\Ailand.iss")
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        Move-Item (Join-Path $OutTempDir "Ailand-3.1.0-Setup.exe") $SetupExe -Force
    } finally {
        if (Test-Path $StageDir) { Remove-Item $StageDir -Recurse -Force -ErrorAction SilentlyContinue }
        if (Test-Path $OutTempDir) { Remove-Item $OutTempDir -Recurse -Force -ErrorAction SilentlyContinue }
    }
} else {
    Write-Host "ISCC.exe no encontrado; omitiendo compilacion de Setup.exe (ZIP portable generado)."
}

Write-Host "[5/5] Calculando hashes SHA-256..."
$SumFile = Join-Path $ReleaseDir "SHA256SUMS.txt"
$Lines = @()
foreach ($artifact in @($ZipPath, $SetupExe, (Join-Path $AppDist "Ailand.exe"))) {
    if (Test-Path $artifact) {
        $h = (Get-FileHash -Path $artifact -Algorithm SHA256).Hash.ToLowerInvariant()
        $rel = $artifact.Replace("$Root\", "").Replace("\", "/")
        $Lines += "$h  $rel"
    }
}
$Lines | Set-Content -Path $SumFile -Encoding UTF8

$DistBytes = (Get-ChildItem -Path $AppDist -Recurse -File | Measure-Object -Property Length -Sum).Sum
$DistMb = [math]::Round($DistBytes / 1MB, 2)
$ZipMb = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host "RELEASE_READY | dist=$DistMb MB | zip=$ZipMb MB | iscc=$([bool]$Iscc)"
