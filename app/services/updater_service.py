"""Servicio de auto-actualización desde GitHub Releases para Ailand."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

from app.config import APP_VERSION, GITHUB_RELEASES_API, GITHUB_REPO, UPDATES_DIR, USER_AGENT
from app.http_client import HttpClientError, http_get_bytes, http_get_json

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


def _validate_github_https_url(url: str) -> bool:
    """Valida que la URL use HTTPS y pertenezca estrictamente a dominios oficiales de GitHub."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    return host in _ALLOWED_UPDATE_HOSTS


def _validate_zip_archive_safe(zip_path: Path) -> tuple[bool, str]:
    """Verifica que el ZIP no contenga rutas absolutas, traversal ('..') ni symlinks peligrosos."""
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                if not name or name.startswith("/") or "\x00" in name:
                    return False, f"Entrada ZIP inválida: {info.filename}"
                # Detectar prefijos de unidad Windows (ej. C:/...)
                if len(name) >= 2 and name[1] == ":" and name[0].isalpha():
                    return False, f"Ruta absoluta en ZIP: {info.filename}"
                parts = [p for p in name.split("/") if p]
                if ".." in parts:
                    return False, f"Path traversal detectado en ZIP: {info.filename}"
                # Bloquear enlaces simbólicos Unix empaquetados (S_IFLNK = 0o120000)
                unix_mode = (info.external_attr >> 16) & 0o170000
                if unix_mode == 0o120000:
                    return False, f"Enlace simbólico no permitido en ZIP: {info.filename}"
        return True, ""
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        return False, f"Archivo ZIP corrupto o ilegible: {exc}"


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
        self._checking = False
        self._downloading = False
        self._latest_info: Optional[UpdateInfo] = None
        self._downloaded_path: str = ""

    @property
    def latest_info(self) -> Optional[UpdateInfo]:
        return self._latest_info

    @property
    def downloaded_path(self) -> str:
        return self._downloaded_path

    def check_for_updates(self, silent: bool = False) -> None:
        if self._checking:
            return
        self._checking = True
        self.check_started.emit()
        threading.Thread(
            target=self._check_worker,
            args=(bool(silent),),
            name="ailand-updater-check",
            daemon=True,
        ).start()

    def _check_worker(self, silent: bool) -> None:
        try:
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

            if status != 200 or not isinstance(data, dict):
                raise HttpClientError(status, f"GitHub HTTP {status}")

            tag = str(data.get("tag_name") or "").strip()
            ver = tag.lstrip("vV") or str(data.get("name") or "").strip()
            if not ver or not is_newer_version(ver, APP_VERSION):
                self._latest_info = None
                self.up_to_date.emit(APP_VERSION)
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
            self._latest_info = info
            self.update_available.emit(info)
        except Exception as exc:
            msg = _format_updater_error(exc)
            log.debug("Actualizador check (%s): %s", "silent" if silent else "manual", msg)
            if not silent:
                self.check_failed.emit(msg)
        finally:
            self._checking = False

    def download_latest(self) -> None:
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
            safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", info.asset_name or "Ailand.exe")
            dest = UPDATES_DIR / f"update_{info.version}_{safe_name}"
            tmp_dest = UPDATES_DIR / f".partial_{safe_name}"

            req = urllib.request.Request(
                info.download_url,
                headers={"User-Agent": USER_AGENT, "Accept": "application/octet-stream"},
            )
            self.download_progress.emit(0)
            with urllib.request.urlopen(req, timeout=45.0) as resp:
                get_url = getattr(resp, "geturl", None)
                final_url = str((get_url() if callable(get_url) else None) or info.download_url)
                if not _validate_github_https_url(final_url):
                    raise RuntimeError("Redirección de descarga fuera de GitHub HTTPS; cancelado.")
                total = int(resp.headers.get("Content-Length") or 0)
                read_bytes = 0
                last_pct = -1
                with open(tmp_dest, "wb") as out:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        out.write(chunk)
                        read_bytes += len(chunk)
                        if total > 0:
                            pct = min(99, int((read_bytes * 100) / total))
                            if pct != last_pct:
                                last_pct = pct
                                self.download_progress.emit(pct)

            try:
                sc, raw_sha = http_get_bytes(
                    info.sha256_url, headers={"User-Agent": USER_AGENT}, timeout=10.0
                )
            except Exception as exc:
                raise RuntimeError(f"No se pudo descargar SHA-256; instalación cancelada ({exc}).") from exc

            if sc != 200:
                raise RuntimeError(f"SHA-256 no disponible (HTTP {sc}); instalación cancelada.")

            sha_txt = raw_sha.decode("utf-8", errors="ignore")
            if not _verify_sha256_text(tmp_dest, sha_txt, expected_filename=info.asset_name):
                raise RuntimeError("El SHA-256 no corresponde al archivo exacto; instalación cancelada.")

            if tmp_dest.suffix.lower() == ".zip":
                zip_ok, zip_err = _validate_zip_archive_safe(tmp_dest)
                if not zip_ok:
                    raise RuntimeError(zip_err)

            if dest.exists():
                dest.unlink()
            tmp_dest.replace(dest)
            self._downloaded_path = str(dest)
            self.download_progress.emit(100)
            self.download_ready.emit(str(dest))
        except Exception as exc:
            if tmp_dest is not None:
                try:
                    tmp_dest.unlink(missing_ok=True)
                except OSError:
                    pass
            log.warning("Fallo descargando actualización: %s", exc)
            self.download_failed.emit(str(exc)[:140])
        finally:
            self._downloading = False

    def apply_update_and_restart(self, downloaded_path: str) -> tuple[bool, str]:
        """Reemplaza el .exe congelado en caliente tras cerrar el proceso actual y lo relanza."""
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
        bat_path = UPDATES_DIR / "apply_update.bat"
        pid = os.getpid()

        if src.suffix.lower() == ".exe":
            bak_exe = current_exe.with_suffix(".exe.bak")
            script = (
                "@echo off\n"
                "setlocal\n"
                f"set PID={pid}\n"
                ":waitloop\n"
                "tasklist /FI \"PID eq %PID%\" 2>NUL | find \"%PID%\" >NUL\n"
                "if %ERRORLEVEL%==0 (\n"
                "  timeout /t 1 /nobreak >NUL\n"
                "  goto waitloop\n"
                ")\n"
                "timeout /t 1 /nobreak >NUL\n"
                f"if exist \"{bak_exe}\" del /f /q \"{bak_exe}\"\n"
                f"move /y \"{current_exe}\" \"{bak_exe}\" >NUL\n"
                f"move /y \"{src}\" \"{current_exe}\" >NUL\n"
                "if not %ERRORLEVEL%==0 (\n"
                f"  if exist \"{bak_exe}\" move /y \"{bak_exe}\" \"{current_exe}\" >NUL\n"
                "  exit /b 1\n"
                ")\n"
                f"start \"\" \"{current_exe}\"\n"
                f"del /f /q \"{bak_exe}\" 2>NUL\n"
                "del \"%~f0\"\n"
            )
            bat_path.write_text(script, encoding="utf-8")
            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(["cmd.exe", "/c", str(bat_path)], creationflags=creation)
            return True, "Aplicando actualización y reiniciando Ailand..."

        if src.suffix.lower() == ".zip":
            zip_ok, zip_err = _validate_zip_archive_safe(src)
            if not zip_ok:
                return False, zip_err

            def _ps_q(p: Path) -> str:
                return str(p).replace("'", "''")

            ps_path = UPDATES_DIR / "apply_zip_update.ps1"
            stage_dir = UPDATES_DIR / "stage_unzip"
            app_dir = current_exe.parent
            ps_script = (
                f"$ErrorActionPreference = 'Stop'\n"
                f"$pidToWait = {pid}\n"
                f"for ($i = 0; $i -lt 30; $i++) {{\n"
                f"  if (-not (Get-Process -Id $pidToWait -ErrorAction SilentlyContinue)) {{ break }}\n"
                f"  Start-Sleep -Milliseconds 350\n"
                f"}}\n"
                f"Start-Sleep -Milliseconds 400\n"
                f"$stage = '{_ps_q(stage_dir)}'\n"
                f"if (Test-Path $stage) {{ Remove-Item $stage -Recurse -Force }}\n"
                f"Expand-Archive -Path '{_ps_q(src)}' -DestinationPath $stage -Force\n"
                f"$srcRoot = $stage\n"
                f"if (-not (Test-Path (Join-Path $srcRoot 'Ailand.exe'))) {{\n"
                f"  $sub = Get-ChildItem $stage -Directory | Where-Object {{ Test-Path (Join-Path $_.FullName 'Ailand.exe') }} | Select-Object -First 1\n"
                f"  if ($sub) {{ $srcRoot = $sub.FullName }}\n"
                f"}}\n"
                f"if (Test-Path (Join-Path $srcRoot 'Ailand.exe')) {{\n"
                f"  for ($attempt = 0; $attempt -lt 6; $attempt++) {{\n"
                f"    try {{\n"
                f"      Copy-Item (Join-Path $srcRoot '*') '{_ps_q(app_dir)}' -Recurse -Force\n"
                f"      break\n"
                f"    }} catch {{\n"
                f"      if ($attempt -eq 5) {{ throw }}\n"
                f"      Start-Sleep -Milliseconds 400\n"
                f"    }}\n"
                f"  }}\n"
                f"}}\n"
                f"Start-Process -FilePath '{_ps_q(current_exe)}'\n"
                f"Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue\n"
                f"Remove-Item '{_ps_q(src)}' -Force -ErrorAction SilentlyContinue\n"
                f"Remove-Item $PSCommandPath -Force -ErrorAction SilentlyContinue\n"
            )
            ps_path.write_text(ps_script, encoding="utf-8")
            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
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
