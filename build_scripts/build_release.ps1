<#
.SYNOPSIS
Compila el paquete rapido (--onedir) de Ailand v4.4.0, valida --smoke-test y genera Ailand-Windows.zip + SHA-256.
#>

param([switch]$SkipPyInstaller)

$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $VenvPy) {
    $Py = $VenvPy
} else {
    $Py = (Get-Command python).Source
}

$WorkDir = Join-Path $env:TEMP "Ailand_build"
$DistDir = Join-Path $Root "dist"
$ReleaseDir = Join-Path $Root "release"
$AppDist = Join-Path $DistDir "Ailand"
$DistExe = Join-Path $AppDist "Ailand.exe"
$ZipPath = Join-Path $ReleaseDir "Ailand-Windows.zip"

Write-Host "[1/4] Verificando consistencia de version e icono de marca..."
& $Py (Join-Path $Root "build_scripts\sync_version.py") --check
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if (-not (Test-Path (Join-Path $Root "assets\ailand.ico"))) {
    & $Py (Join-Path $Root "build_scripts\make_icon.py")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null

if (-not $SkipPyInstaller) {
    Write-Host "[2/4] Compilando Ailand (--onedir para arranque instantaneo)..."
    $OldOnefile = Join-Path $DistDir "Ailand.exe"
    if (Test-Path $OldOnefile) { Remove-Item $OldOnefile -Force }
    if (Test-Path $AppDist) { Remove-Item $AppDist -Recurse -Force }
    if (Test-Path $WorkDir) { Remove-Item $WorkDir -Recurse -Force }

    & $Py -m PyInstaller --noconfirm --clean `
        --workpath $WorkDir `
        --distpath $DistDir `
        (Join-Path $Root "build_scripts\Ailand.spec")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    Write-Host "[2/4] Reutilizando compilacion existente en dist\Ailand..."
    if (-not (Test-Path $DistExe)) {
        throw "No existe $DistExe"
    }
}

Write-Host "[3/4] Copiando avisos legales, ejecutando --smoke-test y empaquetando Ailand-Windows.zip..."
foreach ($LegalFile in @("LICENSE", "THIRD_PARTY_NOTICES.md")) {
    $SrcLegal = Join-Path $Root $LegalFile
    if (-not (Test-Path $SrcLegal)) {
        throw "Falta archivo legal obligatorio: $SrcLegal"
    }
    Copy-Item -Path $SrcLegal -Destination (Join-Path $AppDist $LegalFile) -Force
}

$env:AILAND_NO_AUTO_UPDATE = "1"
$SmokeOut = & $DistExe --smoke-test 2>&1 | Out-String
$SmokeExit = $LASTEXITCODE
Write-Host $SmokeOut.Trim()
if ($SmokeExit -ne 0 -or $SmokeOut -notmatch "FROZEN_SMOKE_OK") {
    throw "Fallo smoke-test de Ailand.exe (exit=$SmokeExit)"
}

if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Compress-Archive -Path (Join-Path $AppDist "*") -DestinationPath $ZipPath -CompressionLevel Optimal

Write-Host "[4/4] Generando hashes SHA-256..."
$HashHex = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -Path "$ZipPath.sha256" -Value "$HashHex  Ailand-Windows.zip" -Encoding UTF8
Set-Content -Path (Join-Path $ReleaseDir "SHA256SUMS.txt") -Value "$HashHex  release/Ailand-Windows.zip" -Encoding UTF8

$SizeMb = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host "Build completado: $DistExe y $ZipPath ($SizeMb MB)"
