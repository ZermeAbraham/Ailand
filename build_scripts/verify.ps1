<#
.SYNOPSIS
Ejecuta la suite unificada de verificacion de Ailand (Ruff, version, tests unitarios, integracion y verify_app.py).
#>

param([string]$ExpectedTag = "")

$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $VenvPy) {
    $Py = $VenvPy
} else {
    $Py = (Get-Command python).Source
}

$VenvRuff = Join-Path $Root ".venv\Scripts\ruff.exe"
$RuffExe = $null
if (Test-Path $VenvRuff) {
    $RuffExe = $VenvRuff
} else {
    $RuffCmd = Get-Command ruff -ErrorAction SilentlyContinue
    if ($RuffCmd) {
        $RuffExe = $RuffCmd.Source
    }
}

$PrevNoAutoUpdate = $env:AILAND_NO_AUTO_UPDATE
$PrevQtPlatform = $env:QT_QPA_PLATFORM

Push-Location $Root
try {
    Write-Host "[1/5] Lint con Ruff..."
    if ($RuffExe) {
        & $RuffExe check .
    } else {
        & $Py -m ruff check .
    }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "[2/5] Verificando consistencia de version..."
    $SyncArgs = @((Join-Path $Root "build_scripts\sync_version.py"), "--check")
    if (-not [string]::IsNullOrWhiteSpace($ExpectedTag)) {
        $SyncArgs += @("--expected-tag", $ExpectedTag.Trim())
    }
    & $Py @SyncArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    $env:AILAND_NO_AUTO_UPDATE = "1"
    $env:QT_QPA_PLATFORM = "offscreen"

    Write-Host "[3/5] Ejecutando tests unitarios..."
    & $Py -m unittest discover -s tests/unit -p "test_*.py" -v
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "[4/5] Ejecutando tests de integracion..."
    & $Py -m unittest discover -s tests/integration -p "test_*.py" -v
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "[5/5] Ejecutando suite automatizada verify_app.py..."
    & $Py tests/verify_app.py
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "VERIFY_OK"
} finally {
    Pop-Location
    if ($null -eq $PrevNoAutoUpdate) {
        Remove-Item Env:AILAND_NO_AUTO_UPDATE -ErrorAction SilentlyContinue
    } else {
        $env:AILAND_NO_AUTO_UPDATE = $PrevNoAutoUpdate
    }
    if ($null -eq $PrevQtPlatform) {
        Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
    } else {
        $env:QT_QPA_PLATFORM = $PrevQtPlatform
    }
}
