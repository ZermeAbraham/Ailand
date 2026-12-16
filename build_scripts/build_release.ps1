<#
.SYNOPSIS
Compila el ejecutable unico Windows (--onefile) de Ailand v3.2.0, verifica --smoke-test y genera SHA-256.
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
$DistExe = Join-Path $DistDir "Ailand.exe"
$ReleaseExe = Join-Path $ReleaseDir "Ailand.exe"

Write-Host "[1/4] Verificando icono de marca..."
if (-not (Test-Path (Join-Path $Root "assets\ailand.ico"))) {
    & $Py (Join-Path $Root "build_scripts\make_icon.py")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null

if (-not $SkipPyInstaller) {
    Write-Host "[2/4] Compilando Ailand.exe con PyInstaller (--onefile, workpath en TEMP)..."
    if (Test-Path $DistExe) { Remove-Item $DistExe -Force }
    $OldOnedir = Join-Path $DistDir "Ailand"
    if (Test-Path $OldOnedir) { Remove-Item $OldOnedir -Recurse -Force }
    if (Test-Path $WorkDir) { Remove-Item $WorkDir -Recurse -Force }

    & $Py -m PyInstaller --noconfirm --clean `
        --workpath $WorkDir `
        --distpath $DistDir `
        (Join-Path $Root "build_scripts\Ailand.spec")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    Write-Host "[2/4] Reutilizando compilacion existente en dist\Ailand.exe..."
    if (-not (Test-Path $DistExe)) {
        throw "No existe $DistExe"
    }
}

Write-Host "[3/4] Copiando a release\Ailand.exe y ejecutando --smoke-test..."
Copy-Item $DistExe $ReleaseExe -Force
$env:AILAND_NO_AUTO_UPDATE = "1"
$SmokeOut = & $ReleaseExe --smoke-test 2>&1 | Out-String
$SmokeExit = $LASTEXITCODE
Write-Host $SmokeOut.Trim()
if ($SmokeExit -ne 0 -or $SmokeOut -notmatch "FROZEN_SMOKE_OK") {
    throw "Fallo smoke-test de Ailand.exe (exit=$SmokeExit)"
}

Write-Host "[4/4] Generando Ailand.exe.sha256 y SHA256SUMS.txt..."
$HashHex = (Get-FileHash -Path $ReleaseExe -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -Path "$ReleaseExe.sha256" -Value "$HashHex  Ailand.exe" -Encoding UTF8
Set-Content -Path (Join-Path $ReleaseDir "SHA256SUMS.txt") -Value "$HashHex  release/Ailand.exe" -Encoding UTF8

$SizeMb = [math]::Round((Get-Item $ReleaseExe).Length / 1MB, 2)
Write-Host "Build completado: $ReleaseExe ($SizeMb MB)"
