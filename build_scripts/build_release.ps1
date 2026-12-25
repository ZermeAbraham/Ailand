<#
.SYNOPSIS
Compila el paquete rapido (--onedir) de Ailand, valida --smoke-test y genera Ailand-Windows.zip + SHA-256 + update_manifest.json.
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

$PrevNoAutoUpdate = $env:AILAND_NO_AUTO_UPDATE
try {
    $env:AILAND_NO_AUTO_UPDATE = "1"
    $SmokeOut = & $DistExe --smoke-test 2>&1 | Out-String
    $SmokeExit = $LASTEXITCODE
    Write-Host $SmokeOut.Trim()
    if ($SmokeExit -ne 0 -or $SmokeOut -notmatch "FROZEN_SMOKE_OK") {
        throw "Fallo smoke-test de Ailand.exe (exit=$SmokeExit)"
    }
} finally {
    if ($null -eq $PrevNoAutoUpdate) {
        Remove-Item Env:AILAND_NO_AUTO_UPDATE -ErrorAction SilentlyContinue
    } else {
        $env:AILAND_NO_AUTO_UPDATE = $PrevNoAutoUpdate
    }
}

if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Compress-Archive -Path (Join-Path $AppDist "*") -DestinationPath $ZipPath -CompressionLevel Optimal

Write-Host "[4/4] Generando hash SHA-256 y update_manifest.json..."
$HashHex = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
$ZipSize = (Get-Item $ZipPath).Length
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText("$ZipPath.sha256", "$HashHex  Ailand-Windows.zip`n", $Utf8NoBom)

$VerPy = (& $Py -c "import sys; sys.path.insert(0, sys.argv[1]); from app.version import APP_VERSION; print(APP_VERSION)" $Root).Trim()
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($VerPy)) {
    throw "No se pudo leer APP_VERSION desde $Root\app\version.py"
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
$ZipObj = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
try {
    $FileCount = @($ZipObj.Entries | Where-Object { -not $_.FullName.EndsWith('/') }).Count
} finally {
    $ZipObj.Dispose()
}
$ManifestObj = [ordered]@{
    version        = $VerPy
    asset_name     = "Ailand-Windows.zip"
    sha256         = $HashHex
    size_bytes     = [int64]$ZipSize
    file_count     = [int]$FileCount
    required_files = @("Ailand.exe", "_internal")
    trust_level    = "integrity_sha256_only"
    built_at       = (Get-Date).ToUniversalTime().ToString("o")
}
$ManifestPath = Join-Path $ReleaseDir "update_manifest.json"
[System.IO.File]::WriteAllText($ManifestPath, ($ManifestObj | ConvertTo-Json -Depth 4), $Utf8NoBom)

$SizeMb = [math]::Round($ZipSize / 1MB, 2)
Write-Host "Build completado: $DistExe y $ZipPath ($SizeMb MB)"
