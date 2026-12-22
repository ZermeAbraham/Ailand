"""Servicio de auto-actualización desde GitHub Releases para Ailand."""

from __future__ import annotations

import ctypes
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
import zipfile
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

from app.config import APP_VERSION, GITHUB_RELEASES_API, GITHUB_REPO, UPDATES_DIR, USER_AGENT
from app.http_client import HttpClientError, _SafeRedirectHandler, http_get_bytes, http_get_json

log = logging.getLogger("ailand.updater")

_ALLOWED_UPDATE_HOSTS: frozenset[str] = frozenset(
    {
        "github.com",
        "api.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
    }
)
_ORIG_URLOPEN = urllib.request.urlopen

MAX_UPDATE_DOWNLOAD_BYTES = 250 * 1024 * 1024  # 250 MiB (paquete actual ~33 MB)
MAX_SHA256_BYTES = 64 * 1024  # 64 KiB
MAX_ZIP_ENTRIES = 5000  # paquete actual ~866 entradas
MAX_ZIP_UNCOMPRESSED_BYTES = 512 * 1024 * 1024  # 512 MiB (paquete actual ~80 MB)
MAX_ZIP_ENTRY_BYTES = 200 * 1024 * 1024  # 200 MiB
MAX_ZIP_COMPRESSION_RATIO = 100.0  # paquete actual máx ~10.5x
_RATIO_CHECK_MIN_BYTES = 1024 * 1024  # aplicar ratio solo desde 1 MiB descomprimido
_MAX_ZIP_PATH_LEN = 240
_ZIP_READ_CHUNK_BYTES = 64 * 1024
_INVALID_WIN_CHARS = frozenset(':*?"<>|')
_RESERVED_WIN_NAMES: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


def _validate_github_https_url(url: str) -> bool:
    """Valida que la URL use HTTPS, host oficial GitHub y (en github.com/api.github.com) pertenezca a GITHUB_REPO."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in _ALLOWED_UPDATE_HOSTS:
        return False
    repo_low = GITHUB_REPO.strip("/").lower()
    path_low = (parsed.path or "").lower()
    if host == "github.com":
        return path_low.startswith(f"/{repo_low}/")
    if host == "api.github.com":
        return path_low.startswith(f"/repos/{repo_low}/")
    return True


def _open_github_download(req: urllib.request.Request, timeout: float = 45.0):
    """Abre la descarga validando cada salto de redirección (conserva compatibilidad con monkey-patch en tests)."""
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        return urllib.request.urlopen(req, timeout=timeout)
    opener = urllib.request.build_opener(
        _SafeRedirectHandler(url_validator=_validate_github_https_url, max_redirects=5)
    )
    return opener.open(req, timeout=timeout)


def _validate_zip_archive_safe(
    zip_path: Path,
    *,
    max_entries: int = MAX_ZIP_ENTRIES,
    max_uncompressed_bytes: int = MAX_ZIP_UNCOMPRESSED_BYTES,
    max_entry_bytes: int = MAX_ZIP_ENTRY_BYTES,
    max_compression_ratio: float = MAX_ZIP_COMPRESSION_RATIO,
    require_ailand_exe: bool = False,
) -> tuple[bool, str]:
    """Valida seguridad estructural y anti Zip-Bomb (rutas, symlinks, cifrado, límites y CRC real)."""
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            infos = zf.infolist()
            if not infos:
                return False, "Archivo ZIP vacío."
            if len(infos) > max_entries:
                return False, f"Demasiadas entradas en ZIP ({len(infos)} > {max_entries})."

            declared_total = 0
            actual_total = 0
            found_ailand_exe = False

            for info in infos:
                raw_name = info.filename
                name = raw_name.replace("\\", "/")
                if not name or name.startswith("/") or "\x00" in name:
                    return False, f"Entrada ZIP inválida: {raw_name}"
                if len(name) > _MAX_ZIP_PATH_LEN:
                    return False, f"Ruta demasiado larga en ZIP: {raw_name[:80]}"
                # Detectar prefijos de unidad Windows (ej. C:/...)
                if len(name) >= 2 and name[1] == ":" and name[0].isalpha():
                    return False, f"Ruta absoluta en ZIP: {raw_name}"
                parts = [p for p in name.split("/") if p]
                if ".." in parts:
                    return False, f"Path traversal detectado en ZIP: {raw_name}"
                for seg in parts:
                    if any(ch in _INVALID_WIN_CHARS for ch in seg):
                        return False, f"Caracteres inválidos en ruta ZIP: {raw_name}"
                    stem = seg.split(".", 1)[0].rstrip(" ").upper()
                    if stem in _RESERVED_WIN_NAMES:
                        return False, f"Nombre reservado de Windows en ZIP: {raw_name}"
                # Bloquear entradas cifradas
                if info.flag_bits & 0x1:
                    return False, f"Entrada cifrada no permitida en ZIP: {raw_name}"
                # Bloquear symlinks y archivos especiales Unix (permitir 0, regular 0o100000, dir 0o040000)
                unix_mode = (info.external_attr >> 16) & 0o170000
                if unix_mode not in (0, 0o100000, 0o040000):
                    return False, f"Tipo de archivo especial o symlink no permitido en ZIP: {raw_name}"

                if info.file_size < 0 or info.compress_size < 0:
                    return False, f"Tamaño inválido en entrada ZIP: {raw_name}"
                if info.file_size > max_entry_bytes:
                    return False, f"Entrada ZIP excede tamaño máximo ({info.file_size} bytes): {raw_name}"
                declared_total += int(info.file_size)
                if declared_total > max_uncompressed_bytes:
                    return False, "Tamaño descomprimido total del ZIP excede límite permitido."
                if info.file_size >= _RATIO_CHECK_MIN_BYTES:
                    ratio = float(info.file_size) / float(max(1, info.compress_size))
                    if ratio > max_compression_ratio:
                        return False, f"Relación de compresión sospechosa en ZIP ({ratio:.1f}x): {raw_name}"

                if not info.is_dir():
                    if len(parts) in (1, 2) and parts[-1].lower() == "ailand.exe":
                        found_ailand_exe = True
                    # Lectura real por chunks: valida CRC-32 y evita Zip Bombs con cabecera falsificada.
                    entry_actual = 0
                    with zf.open(info, "r") as member:
                        while True:
                            chunk = member.read(_ZIP_READ_CHUNK_BYTES)
                            if not chunk:
                                break
                            entry_actual += len(chunk)
                            actual_total += len(chunk)
                            if entry_actual > max_entry_bytes or actual_total > max_uncompressed_bytes:
                                return False, f"Contenido descomprimido excede límite seguro: {raw_name}"
                    if entry_actual >= _RATIO_CHECK_MIN_BYTES:
                        actual_ratio = float(entry_actual) / float(max(1, info.compress_size))
                        if actual_ratio > max_compression_ratio:
                            return False, f"Relación de compresión real sospechosa ({actual_ratio:.1f}x): {raw_name}"

            if require_ailand_exe and not found_ailand_exe:
                return False, "El paquete ZIP no contiene Ailand.exe."
        return True, ""
    except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib_error_types(), OSError, ValueError, RuntimeError) as exc:
        return False, f"Archivo ZIP corrupto o ilegible: {exc}"


def zlib_error_types() -> type[BaseException]:
    import zlib

    return zlib.error


class _WINTRUST_GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _WINTRUST_FILE_INFO(ctypes.Structure):
    _fields_ = [
        ("cbStruct", wintypes.DWORD),
        ("pcwszFilePath", wintypes.LPCWSTR),
        ("hFile", wintypes.HANDLE),
        ("pgKnownSubject", ctypes.c_void_p),
    ]


class _WINTRUST_DATA(ctypes.Structure):
    _fields_ = [
        ("cbStruct", wintypes.DWORD),
        ("pPolicyCallbackData", ctypes.c_void_p),
        ("pSIPClientData", ctypes.c_void_p),
        ("dwUIChoice", wintypes.DWORD),
        ("fdwRevocationChecks", wintypes.DWORD),
        ("dwUnionChoice", wintypes.DWORD),
        ("pFile", ctypes.POINTER(_WINTRUST_FILE_INFO)),
        ("dwStateAction", wintypes.DWORD),
        ("hWVTStateData", wintypes.HANDLE),
        ("pwszURLReference", wintypes.LPCWSTR),
        ("dwProvFlags", wintypes.DWORD),
        ("dwUIContext", wintypes.DWORD),
        ("pSignatureSettings", ctypes.c_void_p),
    ]


def _verify_pe_and_authenticode(exe_path: Path) -> tuple[bool, str]:
    """Verifica cabecera PE ('MZ') y estado Authenticode en Windows (SHA-256 no prueba autenticidad del editor)."""
    try:
        with open(exe_path, "rb") as f:
            magic = f.read(2)
    except OSError as exc:
        return False, f"No se pudo leer el ejecutable: {exc}"
    if magic != b"MZ":
        return False, "El ejecutable no tiene cabecera PE válida (MZ)."

    if os.name != "nt":
        return True, "integrity_sha256_only"

    try:
        wintrust = ctypes.WinDLL("wintrust", use_last_error=True)
        action_guid = _WINTRUST_GUID(
            0x00AAC56B,
            0xCD44,
            0x11D0,
            (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE),
        )
        file_info = _WINTRUST_FILE_INFO()
        file_info.cbStruct = ctypes.sizeof(_WINTRUST_FILE_INFO)
        file_info.pcwszFilePath = str(exe_path)

        trust_data = _WINTRUST_DATA()
        trust_data.cbStruct = ctypes.sizeof(_WINTRUST_DATA)
        trust_data.dwUIChoice = 2  # WTD_UI_NONE
        trust_data.fdwRevocationChecks = 0  # WTD_REVOKE_NONE
        trust_data.dwUnionChoice = 1  # WTD_CHOICE_FILE
        trust_data.pFile = ctypes.pointer(file_info)
        trust_data.dwStateAction = 0  # WTD_STATEACTION_IGNORE

        wintrust.WinVerifyTrust.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(_WINTRUST_GUID),
            ctypes.POINTER(_WINTRUST_DATA),
        ]
        wintrust.WinVerifyTrust.restype = ctypes.c_long
        res = int(wintrust.WinVerifyTrust(None, ctypes.byref(action_guid), ctypes.byref(trust_data))) & 0xFFFFFFFF
        if res == 0:
            return True, "authenticode_verified"
        if res == 0x800B0100:  # TRUST_E_NOSIGNATURE
            log.info(
                "Actualización verificada por integridad SHA-256 (sin firma Authenticode del editor): %s",
                exe_path.name,
            )
            return True, "integrity_sha256_only"
        return False, f"Firma Authenticode inválida o alterada (0x{res:08X})."
    except Exception as exc:
        log.warning("No se pudo evaluar firma Authenticode (%s); se mantiene SHA-256.", exc)
        return True, "integrity_sha256_only"


def _ps_q(path: Path) -> str:
    return str(path).replace("'", "''")


def _build_exe_update_ps_script(
    pid: int,
    src_exe: Path,
    current_exe: Path,
    updates_dir: Path,
    *,
    relaunch: bool = True,
) -> str:
    """Genera script PowerShell UTF-8 seguro con espera acotada, backup y rollback para reemplazo .exe."""
    err_log = updates_dir / "update_error.log"
    bak_exe = current_exe.with_suffix(".exe.bak")
    relaunch_line = f"  Start-Process -FilePath '{_ps_q(current_exe)}'\n" if relaunch else ""
    rollback_relaunch = f"    Start-Process -FilePath '{_ps_q(current_exe)}'\n" if relaunch else ""
    return (
        "$ErrorActionPreference = 'Stop'\n"
        f"$pidToWait = {int(pid)}\n"
        f"$errLog = '{_ps_q(err_log)}'\n"
        f"$src = '{_ps_q(src_exe)}'\n"
        f"$dst = '{_ps_q(current_exe)}'\n"
        f"$bak = '{_ps_q(bak_exe)}'\n"
        "$exited = $false\n"
        "for ($i = 0; $i -lt 50; $i++) {\n"
        "  if (-not (Get-Process -Id $pidToWait -ErrorAction SilentlyContinue)) { $exited = $true; break }\n"
        "  Start-Sleep -Milliseconds 400\n"
        "}\n"
        "if (-not $exited) {\n"
        "  Add-Content -Path $errLog -Value \"$(Get-Date -Format o) Timeout esperando cierre de PID $pidToWait\" -Encoding UTF8\n"
        "  exit 1\n"
        "}\n"
        "Start-Sleep -Milliseconds 300\n"
        "if (-not (Test-Path $src)) {\n"
        "  Add-Content -Path $errLog -Value \"$(Get-Date -Format o) Archivo de actualización ausente: $src\" -Encoding UTF8\n"
        "  exit 1\n"
        "}\n"
        "try {\n"
        "  if (Test-Path $bak) { Remove-Item $bak -Force -ErrorAction SilentlyContinue }\n"
        "  if (Test-Path $dst) { Copy-Item $dst $bak -Force }\n"
        "  for ($attempt = 0; $attempt -lt 6; $attempt++) {\n"
        "    try {\n"
        "      Copy-Item $src $dst -Force\n"
        "      break\n"
        "    } catch {\n"
        "      if ($attempt -eq 5) { throw }\n"
        "      Start-Sleep -Milliseconds 400\n"
        "    }\n"
        "  }\n"
        f"{relaunch_line}"
        "  if (Test-Path $bak) { Remove-Item $bak -Force -ErrorAction SilentlyContinue }\n"
        "  Remove-Item $src -Force -ErrorAction SilentlyContinue\n"
        "} catch {\n"
        "  Add-Content -Path $errLog -Value \"$(Get-Date -Format o) Error aplicando EXE: $($_.Exception.Message)\" -Encoding UTF8\n"
        "  if (Test-Path $bak) {\n"
        "    try { Copy-Item $bak $dst -Force } catch {}\n"
        f"{rollback_relaunch}"
        "  }\n"
        "  exit 1\n"
        "} finally {\n"
        "  Remove-Item $PSCommandPath -Force -ErrorAction SilentlyContinue\n"
        "}\n"
    )


def _build_zip_update_ps_script(
    pid: int,
    src_zip: Path,
    current_exe: Path,
    updates_dir: Path,
    *,
    relaunch: bool = True,
) -> str:
    """Genera script PowerShell UTF-8 con staging, backup completo y rollback automático ante fallos."""
    stage_dir = updates_dir / "stage_unzip"
    backup_dir = updates_dir / "backup_prev"
    err_log = updates_dir / "update_error.log"
    app_dir = current_exe.parent
    relaunch_line = f"  Start-Process -FilePath '{_ps_q(current_exe)}'\n" if relaunch else ""
    rollback_relaunch = (
        f"  if (Test-Path '{_ps_q(current_exe)}') {{ Start-Process -FilePath '{_ps_q(current_exe)}' }}\n"
        if relaunch
        else ""
    )
    return (
        "$ErrorActionPreference = 'Stop'\n"
        f"$pidToWait = {int(pid)}\n"
        f"$srcZip = '{_ps_q(src_zip)}'\n"
        f"$stage = '{_ps_q(stage_dir)}'\n"
        f"$backup = '{_ps_q(backup_dir)}'\n"
        f"$appDir = '{_ps_q(app_dir)}'\n"
        f"$errLog = '{_ps_q(err_log)}'\n"
        "$exited = $false\n"
        "if ($pidToWait -gt 0) {\n"
        "  for ($i = 0; $i -lt 50; $i++) {\n"
        "    if (-not (Get-Process -Id $pidToWait -ErrorAction SilentlyContinue)) { $exited = $true; break }\n"
        "    Start-Sleep -Milliseconds 400\n"
        "  }\n"
        "} else {\n"
        "  $exited = $true\n"
        "}\n"
        "if (-not $exited) {\n"
        "  Add-Content -Path $errLog -Value \"$(Get-Date -Format o) Timeout esperando cierre de PID $pidToWait\" -Encoding UTF8\n"
        "  exit 1\n"
        "}\n"
        "Start-Sleep -Milliseconds 350\n"
        "$backupReady = $false\n"
        "$installed = $false\n"
        "try {\n"
        "  Add-Type -AssemblyName System.IO.Compression.FileSystem\n"
        "  if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }\n"
        "  [System.IO.Compression.ZipFile]::ExtractToDirectory($srcZip, $stage)\n"
        "  $srcRoot = $stage\n"
        "  if (-not (Test-Path -LiteralPath (Join-Path $srcRoot 'Ailand.exe'))) {\n"
        "    $sub = Get-ChildItem -LiteralPath $stage -Directory | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'Ailand.exe') } | Select-Object -First 1\n"
        "    if ($sub) { $srcRoot = $sub.FullName }\n"
        "  }\n"
        "  if (-not (Test-Path -LiteralPath (Join-Path $srcRoot 'Ailand.exe'))) {\n"
        "    throw 'ZIP sin Ailand.exe tras extracción'\n"
        "  }\n"
        "  if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Recurse -Force }\n"
        "  New-Item -ItemType Directory -Path $backup -Force | Out-Null\n"
        "  Get-ChildItem -LiteralPath $appDir -Force | ForEach-Object {\n"
        "    Copy-Item -LiteralPath $_.FullName -Destination $backup -Recurse -Force\n"
        "  }\n"
        "  $backupReady = $true\n"
        "  for ($attempt = 0; $attempt -lt 6; $attempt++) {\n"
        "    try {\n"
        "      Get-ChildItem -LiteralPath $srcRoot -Force | ForEach-Object {\n"
        "        Copy-Item -LiteralPath $_.FullName -Destination $appDir -Recurse -Force\n"
        "      }\n"
        "      $installed = $true\n"
        "      break\n"
        "    } catch {\n"
        "      if ($attempt -eq 5) { throw }\n"
        "      Start-Sleep -Milliseconds 400\n"
        "    }\n"
        "  }\n"
        f"{relaunch_line}"
        "} catch {\n"
        "  Add-Content -Path $errLog -Value \"$(Get-Date -Format o) Error aplicando ZIP (ejecutando rollback): $($_.Exception.Message)\" -Encoding UTF8\n"
        "  if ($backupReady -and (Test-Path -LiteralPath $backup)) {\n"
        "    Get-ChildItem -LiteralPath $appDir -Force | ForEach-Object {\n"
        "      try { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction Stop } catch {}\n"
        "    }\n"
        "    Get-ChildItem -LiteralPath $backup -Force | ForEach-Object {\n"
        "      try { Copy-Item -LiteralPath $_.FullName -Destination $appDir -Recurse -Force -ErrorAction Stop } catch {}\n"
        "    }\n"
        "  }\n"
        f"{rollback_relaunch}"
        "  exit 1\n"
        "} finally {\n"
        "  if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }\n"
        "  if ($installed) {\n"
        "    if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue }\n"
        "    if (Test-Path -LiteralPath $srcZip) { Remove-Item -LiteralPath $srcZip -Force -ErrorAction SilentlyContinue }\n"
        "  }\n"
        "  if (Test-Path -LiteralPath $PSCommandPath) { Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue }\n"
        "}\n"
    )


def _cleanup_stale_update_artifacts(updates_dir: Path = UPDATES_DIR) -> None:
    """Limpia archivos parciales/staging huérfanos de descargas interrumpidas."""
    try:
        if not updates_dir.exists():
            return
        for p in updates_dir.glob(".partial_*"):
            try:
                if p.is_file():
                    p.unlink(missing_ok=True)
            except OSError:
                pass
        stage = updates_dir / "stage_unzip"
        if stage.exists() and stage.is_dir():
            shutil.rmtree(stage, ignore_errors=True)
    except OSError:
        pass


@dataclass
class UpdateInfo:
    version: str
    tag_name: str
    release_notes: str
    asset_name: str
    download_url: str
    sha256_url: str = ""
    html_url: str = ""
    published_at: str = ""


def parse_version(v: str) -> tuple[int, ...]:
    """Convierte 'v3.2.0' o '3.2.0-beta1' a tupla numérica comparable (3, 2, 0)."""
    clean = (v or "").strip().lstrip("vV")
    nums = [int(x) for x in re.findall(r"\d+", clean)[:4]]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    """Devuelve True si latest es estrictamente mayor que current."""
    a = list(parse_version(latest))
    b = list(parse_version(current))
    max_len = max(len(a), len(b))
    a.extend([0] * (max_len - len(a)))
    b.extend([0] * (max_len - len(b)))
    return tuple(a) > tuple(b)


def select_release_asset(
    assets: list[dict], prefer_onefile_exe: bool = True
) -> tuple[Optional[dict], str]:
    """Elige el mejor artefacto (.exe portable preferido para --onefile, o .zip) y su .sha256."""
    if not isinstance(assets, list):
        return None, ""
    valid = [a for a in assets if isinstance(a, dict) and a.get("browser_download_url")]
    sha_map: dict[str, str] = {}
    sums_url = ""
    for a in valid:
        name = str(a.get("name") or "")
        nl = name.lower()
        if nl.endswith(".sha256"):
            base = nl[:-7]
            sha_map[base] = str(a["browser_download_url"])
            sha_map[nl] = str(a["browser_download_url"])
        elif nl in ("sha256sums.txt", "sha256sums"):
            sums_url = str(a["browser_download_url"])

    exe_candidates: list[dict] = []
    zip_candidates: list[dict] = []
    for a in valid:
        name_l = str(a.get("name") or "").lower()
        if name_l.endswith(".exe") and "setup" not in name_l and "installer" not in name_l:
            if name_l == "ailand.exe":
                exe_candidates.insert(0, a)
            else:
                exe_candidates.append(a)
        elif name_l.endswith(".zip"):
            zip_candidates.append(a)

    chosen: Optional[dict] = None
    if prefer_onefile_exe:
        chosen = exe_candidates[0] if exe_candidates else (zip_candidates[0] if zip_candidates else None)
    else:
        chosen = zip_candidates[0] if zip_candidates else (exe_candidates[0] if exe_candidates else None)

    if chosen is None:
        return None, ""
    cname_l = str(chosen.get("name") or "").lower()
    sha_url = sha_map.get(cname_l) or sha_map.get(f"{cname_l}.sha256") or sums_url
    return chosen, sha_url


def _verify_sha256_text(file_path: Path, sha_text: str, expected_filename: str = "") -> bool:
    """Verifica estrictamente que exista un SHA-256 válido y coincida con el archivo exacto."""
    entries: list[tuple[str, str]] = []
    for line in (sha_text or "").splitlines():
        clean = line.strip()
        if not clean:
            continue
        m = re.match(r"^([a-fA-F0-9]{64})(?:\s+\*?(.+?))?$", clean)
        if not m:
            continue
        digest = m.group(1).lower()
        fname_raw = (m.group(2) or "").strip()
        fname_base = fname_raw.replace("\\", "/").split("/")[-1].lower() if fname_raw else ""
        entries.append((digest, fname_base))

    if not entries:
        return False

    target_base = (expected_filename or "").replace("\\", "/").split("/")[-1].strip().lower()
    expected = ""
    has_any_filename = any(fn for _dig, fn in entries)
    if target_base and has_any_filename:
        for dig, fn in entries:
            if fn == target_base:
                expected = dig
                break
        if not expected:
            return False
    elif has_any_filename and not target_base:
        return False
    elif len(entries) == 1:
        expected = entries[0][0]
    else:
        return False

    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return hmac.compare_digest(h.hexdigest().lower(), expected)


def _is_frozen_onefile() -> bool:
    if not getattr(sys, "frozen", False):
        return False
    # En --onefile sys._MEIPASS apunta a temp (_MEI...), mientras sys.executable vive fuera
    meipass = getattr(sys, "_MEIPASS", "")
    exe_dir = str(Path(sys.executable).resolve().parent).lower()
    if meipass and exe_dir != str(Path(meipass).resolve()).lower():
        return True
    return not (Path(sys.executable).resolve().parent / "_internal").exists()


def _format_updater_error(exc: Exception) -> str:
    """Convierte errores HTTP/red de GitHub en mensajes claros para la UI."""
    if isinstance(exc, HttpClientError):
        if exc.status_code == 404:
            return "No hay release público en GitHub (verifica que el repo sea público y tenga un Release)."
        if exc.status_code == 403:
            if "rate limit" in (exc.message or "").lower():
                return "Límite de consultas de GitHub alcanzado. Intenta en unos minutos."
            return "Acceso denegado en GitHub (HTTP 403)."
        if exc.status_code == 0:
            return "Sin conexión con GitHub."
        clean = (exc.message or "").strip()
        try:
            obj = json.loads(clean)
            if isinstance(obj, dict) and obj.get("message"):
                clean = str(obj["message"]).strip()
        except Exception:
            pass
        if clean:
            return f"GitHub HTTP {exc.status_code}: {clean}"[:140]
        return f"GitHub HTTP {exc.status_code}"
    return (str(exc) or "Error consultando GitHub")[:140]


class UpdaterService(QObject):
    """Consulta GitHub Releases, descarga el binario más reciente y aplica el reemplazo atómico."""

    check_started = Signal()
    update_available = Signal(object)  # UpdateInfo
    up_to_date = Signal(str)
    check_failed = Signal(str)
    download_progress = Signal(int)
    download_ready = Signal(str)
    download_failed = Signal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._checking = False
        self._downloading = False
        self._latest_info: Optional[UpdateInfo] = None
        self._downloaded_path: str = ""

    def shutdown(self) -> None:
        self._stop_event.set()

    def _safe_emit(self, sig, *args) -> None:
        if self._stop_event.is_set():
            return
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    @property
    def latest_info(self) -> Optional[UpdateInfo]:
        with self._lock:
            return self._latest_info

    @property
    def downloaded_path(self) -> str:
        with self._lock:
            return self._downloaded_path

    def check_for_updates(self, silent: bool = False) -> None:
        if self._stop_event.is_set():
            return
        with self._lock:
            if self._checking:
                return
            self._checking = True
        self._safe_emit(self.check_started)
        threading.Thread(
            target=self._check_worker,
            args=(bool(silent),),
            name="ailand-updater-check",
            daemon=True,
        ).start()

    def _check_worker(self, silent: bool) -> None:
        try:
            if self._stop_event.is_set():
                return
            headers = {
                "Accept": "application/vnd.github+json",
                "User-Agent": USER_AGENT,
            }
            try:
                status, data = http_get_json(GITHUB_RELEASES_API, headers=headers, timeout=8.0)
            except HttpClientError as exc:
                if exc.status_code != 404:
                    raise
                fallback_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=5"
                fb_status, fb_list = http_get_json(fallback_url, headers=headers, timeout=8.0)
                chosen_rel: Optional[dict] = None
                if fb_status == 200 and isinstance(fb_list, list):
                    for item in fb_list:
                        if isinstance(item, dict) and not item.get("draft") and item.get("assets"):
                            chosen_rel = item
                            break
                    if chosen_rel is None:
                        for item in fb_list:
                            if isinstance(item, dict) and not item.get("draft"):
                                chosen_rel = item
                                break
                if chosen_rel is None:
                    raise HttpClientError(404, "No published releases found") from exc
                status, data = 200, chosen_rel

            if self._stop_event.is_set():
                return
            if status != 200 or not isinstance(data, dict):
                raise HttpClientError(status, f"GitHub HTTP {status}")

            tag = str(data.get("tag_name") or "").strip()
            ver = tag.lstrip("vV") or str(data.get("name") or "").strip()
            if not ver or not is_newer_version(ver, APP_VERSION):
                with self._lock:
                    self._latest_info = None
                self._safe_emit(self.up_to_date, APP_VERSION)
                return

            asset, sha_url = select_release_asset(
                data.get("assets") or [],
                prefer_onefile_exe=_is_frozen_onefile(),
            )
            if asset is None:
                raise HttpClientError(422, "El release no contiene Ailand.exe ni paquete compatible.")

            info = UpdateInfo(
                version=ver,
                tag_name=tag or f"v{ver}",
                release_notes=str(data.get("body") or "").strip(),
                asset_name=str(asset.get("name") or "Ailand.exe"),
                download_url=str(asset["browser_download_url"]),
                sha256_url=sha_url,
                html_url=str(data.get("html_url") or ""),
                published_at=str(data.get("published_at") or ""),
            )
            with self._lock:
                self._latest_info = info
            self._safe_emit(self.update_available, info)
        except Exception as exc:
            msg = _format_updater_error(exc)
            log.debug("Actualizador check (%s): %s", "silent" if silent else "manual", msg)
            if not silent:
                self._safe_emit(self.check_failed, msg)
        finally:
            with self._lock:
                self._checking = False

    def download_latest(self) -> None:
        if self._stop_event.is_set():
            return
        with self._lock:
            if self._downloading or self._latest_info is None:
                return
            self._downloading = True
            info = self._latest_info
        threading.Thread(
            target=self._download_worker,
            args=(info,),
            name="ailand-updater-dl",
            daemon=True,
        ).start()

    def _download_worker(self, info: UpdateInfo) -> None:
        tmp_dest: Optional[Path] = None
        try:
            if not info.sha256_url:
                raise RuntimeError("El release no incluye archivo SHA-256; actualización cancelada.")
            if not _validate_github_https_url(info.download_url):
                raise RuntimeError("URL de descarga no permitida (se requiere HTTPS oficial de GitHub).")
            if not _validate_github_https_url(info.sha256_url):
                raise RuntimeError("URL de hash SHA-256 no permitida (se requiere HTTPS oficial de GitHub).")

            UPDATES_DIR.mkdir(parents=True, exist_ok=True)
            _cleanup_stale_update_artifacts(UPDATES_DIR)
            safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", info.asset_name or "Ailand.exe")
            dest = UPDATES_DIR / f"update_{info.version}_{safe_name}"
            tmp_dest = UPDATES_DIR / f".partial_{os.getpid()}_{safe_name}"

            req = urllib.request.Request(
                info.download_url,
                headers={"User-Agent": USER_AGENT, "Accept": "application/octet-stream"},
            )
            self._safe_emit(self.download_progress, 0)
            with _open_github_download(req, timeout=45.0) as resp:
                resp_status = int(getattr(resp, "status", 200) or 200)
                if resp_status != 200:
                    raise RuntimeError(f"Descarga rechazada (HTTP {resp_status}).")
                get_url = getattr(resp, "geturl", None)
                final_url = str((get_url() if callable(get_url) else None) or info.download_url)
                if not _validate_github_https_url(final_url):
                    raise RuntimeError("Redirección de descarga fuera de GitHub HTTPS; cancelado.")
                raw_cl = resp.headers.get("Content-Length") if getattr(resp, "headers", None) is not None else None
                try:
                    total = int(raw_cl) if raw_cl is not None and str(raw_cl).strip() != "" else 0
                except (TypeError, ValueError):
                    total = 0
                if total < 0 or total > MAX_UPDATE_DOWNLOAD_BYTES:
                    raise RuntimeError(f"Tamaño de actualización excede límite máximo ({MAX_UPDATE_DOWNLOAD_BYTES} bytes).")
                read_bytes = 0
                last_pct = -1
                with open(tmp_dest, "wb") as out:
                    while True:
                        if self._stop_event.is_set():
                            raise RuntimeError("Actualización cancelada por cierre de la aplicación.")
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        read_bytes += len(chunk)
                        if read_bytes > MAX_UPDATE_DOWNLOAD_BYTES:
                            raise RuntimeError(
                                f"Descarga excede límite máximo ({MAX_UPDATE_DOWNLOAD_BYTES} bytes); cancelada."
                            )
                        out.write(chunk)
                        if total > 0:
                            pct = min(99, int((read_bytes * 100) / total))
                            if pct != last_pct:
                                last_pct = pct
                                self._safe_emit(self.download_progress, pct)

            if read_bytes <= 0:
                raise RuntimeError("El archivo descargado está vacío.")
            if total > 0 and read_bytes != total:
                raise RuntimeError("Descarga incompleta (Content-Length no coincide).")

            try:
                sc, raw_sha = http_get_bytes(
                    info.sha256_url,
                    headers={"User-Agent": USER_AGENT},
                    timeout=10.0,
                    max_bytes=MAX_SHA256_BYTES,
                    url_validator=_validate_github_https_url,
                )
            except Exception as exc:
                raise RuntimeError(f"No se pudo descargar SHA-256; instalación cancelada ({exc}).") from exc

            if sc != 200:
                raise RuntimeError(f"SHA-256 no disponible (HTTP {sc}); instalación cancelada.")

            sha_txt = raw_sha.decode("utf-8", errors="ignore")
            if not _verify_sha256_text(tmp_dest, sha_txt, expected_filename=info.asset_name):
                raise RuntimeError("El SHA-256 no corresponde al archivo exacto; instalación cancelada.")

            if tmp_dest.suffix.lower() == ".zip":
                zip_ok, zip_err = _validate_zip_archive_safe(tmp_dest, require_ailand_exe=True)
                if not zip_ok:
                    raise RuntimeError(zip_err)

            # Reemplazo atómico en Windows sin ventana intermedia de borrado.
            tmp_dest.replace(dest)
            with self._lock:
                self._downloaded_path = str(dest)
            self._safe_emit(self.download_progress, 100)
            self._safe_emit(self.download_ready, str(dest))
        except Exception as exc:
            if tmp_dest is not None:
                try:
                    tmp_dest.unlink(missing_ok=True)
                except OSError:
                    pass
            log.warning("Fallo descargando actualización: %s", exc)
            self._safe_emit(self.download_failed, str(exc)[:140])
        finally:
            with self._lock:
                self._downloading = False

    def apply_update_and_restart(self, downloaded_path: str) -> tuple[bool, str]:
        """Reemplaza el binario congelado con backup y rollback automático tras cerrar el proceso actual."""
        src = Path(downloaded_path)
        if not src.exists():
            return False, "No se encontró el archivo descargado."

        if not getattr(sys, "frozen", False):
            try:
                os.startfile(str(UPDATES_DIR))
            except Exception:
                pass
            return False, f"Descargado en {src.name} (ejecuta desde Ailand.exe para auto-reemplazo)."

        current_exe = Path(sys.executable).resolve()
        UPDATES_DIR.mkdir(parents=True, exist_ok=True)
        pid = os.getpid()
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        if src.suffix.lower() == ".exe":
            pe_ok, pe_info = _verify_pe_and_authenticode(src)
            if not pe_ok:
                return False, pe_info
            ps_path = UPDATES_DIR / "apply_exe_update.ps1"
            ps_script = _build_exe_update_ps_script(pid, src, current_exe, UPDATES_DIR, relaunch=True)
            ps_path.write_text(ps_script, encoding="utf-8-sig")
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
                creationflags=creation,
            )
            return True, "Aplicando actualización y reiniciando Ailand..."

        if src.suffix.lower() == ".zip":
            zip_ok, zip_err = _validate_zip_archive_safe(src, require_ailand_exe=True)
            if not zip_ok:
                return False, zip_err
            ps_path = UPDATES_DIR / "apply_zip_update.ps1"
            ps_script = _build_zip_update_ps_script(pid, src, current_exe, UPDATES_DIR, relaunch=True)
            ps_path.write_text(ps_script, encoding="utf-8-sig")
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
                creationflags=creation,
            )
            return True, "Extrayendo actualización y reiniciando Ailand..."

        try:
            os.startfile(str(src.parent))
        except Exception:
            pass
        return False, f"Paquete descargado en {src.name}."
