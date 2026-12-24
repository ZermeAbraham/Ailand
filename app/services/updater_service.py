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
import uuid
import zipfile
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

from app.config import APP_VERSION, GITHUB_RELEASES_API, GITHUB_REPO, UPDATES_DIR, USER_AGENT
from app.http_client import HttpClientError, _SafeRedirectHandler, http_get_bytes, http_get_json
from app.services.win32_common import GUID as _WINTRUST_GUID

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

UPDATE_LOCK_FILENAME = "update.lock"
UPDATE_STATE_FILENAME = "update_state.json"
UPDATE_HEALTH_FILENAME = "update_health.json"
INSTALLED_MANIFEST_FILENAME = ".ailand_installed_files.json"
UPDATE_HEALTH_TIMEOUT_SEC = 45
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF
_STILL_ACTIVE = 259


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _is_reparse_point(path: Path) -> bool:
    """Detecta symlinks, junctions o reparse points NTFS sin seguir el enlace."""
    try:
        if path.is_symlink():
            return True
        if os.name == "nt":
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
            k32.GetFileAttributesW.restype = wintypes.DWORD
            attrs = int(k32.GetFileAttributesW(str(path)))
            if attrs != _INVALID_FILE_ATTRIBUTES and (attrs & _FILE_ATTRIBUTE_REPARSE_POINT):
                return True
    except OSError:
        return False
    return False


def _assert_no_reparse_points(root: Path, *, max_depth: int = 8) -> tuple[bool, str]:
    """Verifica que root y sus descendientes no contengan symlinks/junctions/reparse points."""
    if not root.exists() and not root.is_symlink():
        return True, ""
    if _is_reparse_point(root):
        return False, f"Reparse point/junction no permitido en: {root}"
    if not root.is_dir():
        return True, ""

    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth >= max_depth:
            continue
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    p = Path(entry.path)
                    if _is_reparse_point(p):
                        return False, f"Reparse point/junction no permitido en: {p}"
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((p, depth + 1))
                    except OSError:
                        continue
        except OSError as exc:
            return False, f"No se pudo inspeccionar {cur}: {exc}"
    return True, ""


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".tmp_{os.getpid()}_{uuid.uuid4().hex[:8]}_{path.name}"
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    try:
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _read_json_safe(path: Path) -> Optional[dict]:
    try:
        if not path.is_file():
            return None
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def read_update_state(updates_dir: Path = UPDATES_DIR) -> Optional[dict]:
    return _read_json_safe(updates_dir / UPDATE_STATE_FILENAME)


def write_update_state(state: dict, updates_dir: Path = UPDATES_DIR) -> None:
    data = dict(state or {})
    data["updated_at"] = _utc_now_iso()
    _atomic_write_json(updates_dir / UPDATE_STATE_FILENAME, data)


def clear_update_state(updates_dir: Path = UPDATES_DIR) -> None:
    try:
        (updates_dir / UPDATE_STATE_FILENAME).unlink(missing_ok=True)
    except OSError:
        pass


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            k32.GetExitCodeProcess.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL
            h = k32.OpenProcess(0x1000, False, int(pid))
            if not h:
                err = ctypes.get_last_error()
                # ERROR_ACCESS_DENIED (5) implica que el proceso existe con más privilegios
                return err == 5
            try:
                exit_code = wintypes.DWORD(0)
                if k32.GetExitCodeProcess(h, ctypes.byref(exit_code)):
                    return int(exit_code.value) == _STILL_ACTIVE
                return False
            finally:
                k32.CloseHandle(h)
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def is_update_in_progress(updates_dir: Path = UPDATES_DIR) -> bool:
    """Comprueba si otra instancia/script PS1 mantiene un lock de actualización activo."""
    lock_path = updates_dir / UPDATE_LOCK_FILENAME
    if not lock_path.exists():
        return False
    try:
        raw = lock_path.read_text(encoding="utf-8-sig").strip()
    except PermissionError:
        # En Windows, FileShare::None mantenido por el script PS1 provoca PermissionError.
        return True
    except OSError:
        return True
    if not raw:
        return False
    try:
        obj = json.loads(raw)
        pid = int(obj.get("pid") or 0) if isinstance(obj, dict) else 0
    except (ValueError, TypeError):
        return False
    return pid > 0 and _is_pid_alive(pid)


class UpdateProcessLock:
    """Lock exclusivo inter-proceso para impedir dos actualizaciones simultáneas."""

    def __init__(self, updates_dir: Path = UPDATES_DIR, owner: str = "python") -> None:
        self.updates_dir = updates_dir
        self.lock_path = updates_dir / UPDATE_LOCK_FILENAME
        self.owner = owner
        self._acquired = False

    def acquire(self) -> bool:
        self.updates_dir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"pid": os.getpid(), "created_at": _utc_now_iso(), "owner": self.owner},
            ensure_ascii=False,
        ).encode("utf-8")
        for attempt in range(2):
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            except FileExistsError:
                if is_update_in_progress(self.updates_dir):
                    return False
                if attempt == 0:
                    try:
                        self.lock_path.unlink(missing_ok=True)
                        continue
                    except OSError:
                        return False
                return False
            except OSError:
                return False
            try:
                os.write(fd, payload)
            finally:
                os.close(fd)
            self._acquired = True
            return True
        return False

    def release(self) -> None:
        if not self._acquired:
            return
        self._acquired = False
        try:
            obj = _read_json_safe(self.lock_path)
            if obj is None or int(obj.get("pid") or 0) == os.getpid():
                self.lock_path.unlink(missing_ok=True)
        except OSError:
            pass

    def __enter__(self) -> UpdateProcessLock:
        if not self.acquire():
            raise RuntimeError("Ya hay una actualización en progreso.")
        return self

    def __exit__(self, *_args) -> None:
        self.release()


def _compute_file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _safe_remove_tree(path: Path) -> bool:
    """Elimina un directorio solo si no contiene reparse points."""
    if not path.exists() and not path.is_symlink():
        return True
    ok, reason = _assert_no_reparse_points(path)
    if not ok:
        log.warning("Limpieza omitida por seguridad (%s)", reason)
        return False
    try:
        shutil.rmtree(path)
        return True
    except OSError as exc:
        log.debug("No se pudo eliminar %s: %s", path, exc)
        return False


def _cleanup_confirmed_artifacts(updates_dir: Path, state: Optional[dict] = None) -> None:
    _safe_remove_tree(updates_dir / "backup_prev")
    _safe_remove_tree(updates_dir / "stage_unzip")
    if isinstance(state, dict):
        src_path = str(state.get("source_path") or "").strip()
        if src_path:
            sp = Path(src_path)
            try:
                if sp.parent.resolve() == updates_dir.resolve() and sp.is_file():
                    sp.unlink(missing_ok=True)
                    meta = Path(f"{sp}.meta.json")
                    meta.unlink(missing_ok=True)
            except OSError:
                pass
        app_dir_str = str(state.get("app_dir") or "").strip()
        if app_dir_str:
            app_dir = Path(app_dir_str)
            try:
                bak_exe = app_dir / "Ailand.exe.bak"
                if bak_exe.is_file():
                    bak_exe.unlink(missing_ok=True)
            except OSError:
                pass
    try:
        (updates_dir / UPDATE_HEALTH_FILENAME).unlink(missing_ok=True)
    except OSError:
        pass
    _cleanup_stale_update_artifacts(updates_dir)


def _append_update_error_log(updates_dir: Path, message: str) -> None:
    try:
        updates_dir.mkdir(parents=True, exist_ok=True)
        err_log = updates_dir / "update_error.log"
        with open(err_log, "a", encoding="utf-8") as f:
            f.write(f"{_utc_now_iso()} {message}\n")
    except OSError:
        pass


def mark_update_app_initialized(
    updates_dir: Path = UPDATES_DIR,
    app_version: str = APP_VERSION,
) -> Optional[dict]:
    """Hito 2 del arranque supervisado: registra que la aplicación inicializó su ventana principal."""
    state = read_update_state(updates_dir)
    if not state:
        return None
    if str(state.get("phase") or "") not in ("pending_confirm", "applying"):
        return None
    payload = {
        "update_id": str(state.get("update_id") or ""),
        "stage": "app_initialized",
        "pid": os.getpid(),
        "version": str(app_version or APP_VERSION),
        "ts": _utc_now_iso(),
    }
    _atomic_write_json(updates_dir / UPDATE_HEALTH_FILENAME, payload)
    return payload


def confirm_update_healthy(
    updates_dir: Path = UPDATES_DIR,
    app_version: str = APP_VERSION,
) -> tuple[bool, str]:
    """Hito 3: confirma salud post-actualización y solo entonces elimina backup/temporales."""
    state = read_update_state(updates_dir)
    if not state:
        return False, "no_pending_update"
    phase = str(state.get("phase") or "")
    if phase not in ("pending_confirm", "applying"):
        return False, f"unexpected_phase:{phase}"

    update_id = str(state.get("update_id") or "")
    health = {
        "update_id": update_id,
        "stage": "app_healthy",
        "pid": os.getpid(),
        "version": str(app_version or APP_VERSION),
        "ts": _utc_now_iso(),
    }
    _atomic_write_json(updates_dir / UPDATE_HEALTH_FILENAME, health)
    new_state = dict(state)
    new_state["phase"] = "confirmed"
    new_state["confirmed_version"] = str(app_version or APP_VERSION)
    new_state["confirmed_at"] = _utc_now_iso()
    write_update_state(new_state, updates_dir)

    # Esperar brevemente si el PS1 supervisor sigue copiando/cerrando antes de limpiar backup.
    if not is_update_in_progress(updates_dir):
        _cleanup_confirmed_artifacts(updates_dir, new_state)
        clear_update_state(updates_dir)
    return True, "confirmed"


def _restore_backup_directory(backup_dir: Path, app_dir: Path) -> tuple[bool, str]:
    ok_b, reason_b = _assert_no_reparse_points(backup_dir)
    if not ok_b:
        return False, reason_b
    ok_a, reason_a = _assert_no_reparse_points(app_dir)
    if not ok_a:
        return False, reason_a
    if not (backup_dir / "Ailand.exe").is_file():
        return False, "Backup incompleto (falta Ailand.exe)."

    errors: list[str] = []
    app_dir.mkdir(parents=True, exist_ok=True)
    for root, dirs, files in os.walk(backup_dir, followlinks=False):
        rel = Path(root).relative_to(backup_dir)
        dst_root = app_dir / rel
        try:
            dst_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            errors.append(str(exc))
            continue
        for fname in files:
            src_f = Path(root) / fname
            dst_f = dst_root / fname
            try:
                shutil.copy2(src_f, dst_f)
            except OSError as exc:
                errors.append(f"{fname}: {exc}")
        dirs[:] = [d for d in dirs if not _is_reparse_point(Path(root) / d)]
    if errors:
        return False, "; ".join(errors[:5])
    if not (app_dir / "Ailand.exe").is_file():
        return False, "Tras restaurar falta Ailand.exe."
    return True, ""


def reconcile_update_state_on_startup(
    updates_dir: Path = UPDATES_DIR,
    app_dir: Optional[Path] = None,
    app_version: str = APP_VERSION,
) -> dict:
    """Reconcilia el estado persistido tras reinicio, apagado o rollback incompleto."""
    if not updates_dir.exists():
        return {"action": "none"}
    state = read_update_state(updates_dir)
    if not state:
        _cleanup_stale_update_artifacts(updates_dir)
        return {"action": "none"}

    if is_update_in_progress(updates_dir):
        return {"action": "active_updater", "phase": str(state.get("phase") or "")}

    phase = str(state.get("phase") or "")
    if phase == "confirmed":
        _cleanup_confirmed_artifacts(updates_dir, state)
        clear_update_state(updates_dir)
        return {"action": "cleaned_confirmed"}

    if phase in ("staging", "backing_up", "scheduled"):
        _safe_remove_tree(updates_dir / "stage_unzip")
        _safe_remove_tree(updates_dir / "backup_prev")
        _cleanup_stale_update_artifacts(updates_dir)
        clear_update_state(updates_dir)
        return {"action": "cleaned_interrupted_pre_apply", "previous_phase": phase}

    if phase in ("applying", "rolling_back"):
        backup_str = str(state.get("backup_dir") or "").strip()
        backup_dir = Path(backup_str) if backup_str else (updates_dir / "backup_prev")
        target_app_dir = app_dir
        if target_app_dir is None:
            saved_app = str(state.get("app_dir") or "").strip()
            target_app_dir = Path(saved_app) if saved_app else None

        if backup_dir.exists() and target_app_dir is not None:
            ok, err = _restore_backup_directory(backup_dir, target_app_dir)
            if ok:
                msg = f"Actualización interrumpida en '{phase}'; backup restaurado automáticamente."
                _append_update_error_log(updates_dir, msg)
                new_state = dict(state)
                new_state["phase"] = "recovered_after_interruption"
                new_state["error"] = msg
                write_update_state(new_state, updates_dir)
                _safe_remove_tree(updates_dir / "stage_unzip")
                return {"action": "recovered_rollback", "detail": msg}
            msg = f"Rollback incompleto tras interrupción en '{phase}': {err}"
            _append_update_error_log(updates_dir, msg)
            new_state = dict(state)
            new_state["phase"] = "rollback_incomplete"
            new_state["error"] = msg
            write_update_state(new_state, updates_dir)
            return {"action": "rollback_incomplete", "detail": msg}

        msg = f"Actualización interrumpida en '{phase}' sin backup disponible."
        _append_update_error_log(updates_dir, msg)
        _safe_remove_tree(updates_dir / "stage_unzip")
        return {"action": "rollback_incomplete", "detail": msg}

    if phase == "pending_confirm":
        return {"action": "pending_confirm", "update_id": str(state.get("update_id") or "")}

    if phase in ("rolled_back", "rollback_incomplete", "failed", "recovered_after_interruption"):
        detail = str(state.get("error") or "")
        _append_update_error_log(updates_dir, f"Estado al iniciar ({phase}): {detail or 'sin detalle'}")
        _safe_remove_tree(updates_dir / "stage_unzip")
        try:
            (updates_dir / UPDATE_HEALTH_FILENAME).unlink(missing_ok=True)
        except OSError:
            pass
        if phase in ("rolled_back", "failed", "recovered_after_interruption"):
            clear_update_state(updates_dir)
            return {"action": phase, "detail": detail}
        # rollback_incomplete conserva backup_prev y el registro para diagnóstico/soporte
        clear_update_state(updates_dir)
        return {"action": phase, "detail": detail}

    _cleanup_stale_update_artifacts(updates_dir)
    return {"action": "unknown_phase", "phase": phase}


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
    require_pe_magic: bool = False,
    require_onedir_layout: bool = False,
) -> tuple[bool, str]:
    """Valida seguridad estructural y anti Zip-Bomb (rutas, symlinks, cifrado, límites, CRC y layout PE/onedir)."""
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
            exe_root_prefix: tuple[str, ...] = ()
            exe_magic = b""
            internal_entries: list[tuple[tuple[str, ...], bool]] = []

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

                is_root_exe = not info.is_dir() and len(parts) in (1, 2) and parts[-1].lower() == "ailand.exe"
                if any(p.lower() == "_internal" for p in parts):
                    internal_entries.append((tuple(p.lower() for p in parts), info.is_dir()))

                if not info.is_dir():
                    if is_root_exe:
                        found_ailand_exe = True
                        exe_root_prefix = tuple(p.lower() for p in parts[:-1])
                    # Lectura real por chunks: valida CRC-32 y evita Zip Bombs con cabecera falsificada.
                    entry_actual = 0
                    first_bytes = b""
                    with zf.open(info, "r") as member:
                        while True:
                            chunk = member.read(_ZIP_READ_CHUNK_BYTES)
                            if not chunk:
                                break
                            if is_root_exe and len(first_bytes) < 2:
                                first_bytes += chunk[: 2 - len(first_bytes)]
                            entry_actual += len(chunk)
                            actual_total += len(chunk)
                            if entry_actual > max_entry_bytes or actual_total > max_uncompressed_bytes:
                                return False, f"Contenido descomprimido excede límite seguro: {raw_name}"
                    if is_root_exe and not exe_magic:
                        exe_magic = first_bytes
                    if entry_actual >= _RATIO_CHECK_MIN_BYTES:
                        actual_ratio = float(entry_actual) / float(max(1, info.compress_size))
                        if actual_ratio > max_compression_ratio:
                            return False, f"Relación de compresión real sospechosa ({actual_ratio:.1f}x): {raw_name}"

            if require_ailand_exe and not found_ailand_exe:
                return False, "El paquete ZIP no contiene Ailand.exe."
            if require_pe_magic and found_ailand_exe and exe_magic != b"MZ":
                return False, "Ailand.exe dentro del ZIP no tiene cabecera PE válida (MZ)."
            if require_onedir_layout:
                expected_prefix = exe_root_prefix + ("_internal",)
                has_internal_dir = False
                has_internal_runtime = False
                for p_tup, is_dir_entry in internal_entries:
                    if len(p_tup) >= len(expected_prefix) and p_tup[: len(expected_prefix)] == expected_prefix:
                        has_internal_dir = True
                        if not is_dir_entry and p_tup[-1].endswith((".dll", ".pyd")):
                            has_internal_runtime = True
                if not has_internal_dir or not has_internal_runtime:
                    return False, "Estructura --onedir incompleta en ZIP (falta _internal o DLLs de runtime)."
        return True, ""
    except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib_error_types(), OSError, ValueError, RuntimeError) as exc:
        return False, f"Archivo ZIP corrupto o ilegible: {exc}"


def zlib_error_types() -> type[BaseException]:
    import zlib

    return zlib.error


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


def _ps_q(path: Path | str) -> str:
    return str(path).replace("'", "''")


def _clean_win_ps_env() -> dict[str, str]:
    """Devuelve copia de os.environ sin PSModulePath para evitar conflictos PS7 -> Windows PowerShell 5.1."""
    return {k: v for k, v in os.environ.items() if k.lower() != "psmodulepath"}


def _ps_common_helpers() -> str:
    return (
        "function Get-FileSha256Hex([string]$filePath) {\n"
        "  $stream = [System.IO.File]::OpenRead($filePath)\n"
        "  $sha = [System.Security.Cryptography.SHA256]::Create()\n"
        "  try {\n"
        "    $hash = $sha.ComputeHash($stream)\n"
        "    return [System.BitConverter]::ToString($hash).Replace('-', '').ToLowerInvariant()\n"
        "  } finally {\n"
        "    $stream.Close()\n"
        "    $stream.Dispose()\n"
        "    $sha.Dispose()\n"
        "  }\n"
        "}\n"
        "function Test-HealthConfirmed([string]$healthPath, [string]$expectedId) {\n"
        "  if (-not (Test-Path -LiteralPath $healthPath)) { return $false }\n"
        "  try {\n"
        "    $hObj = Get-Content -LiteralPath $healthPath -Raw -Encoding UTF8 | ConvertFrom-Json\n"
        "    return ($hObj.update_id -eq $expectedId -and $hObj.stage -eq 'app_healthy')\n"
        "  } catch {\n"
        "    return $false\n"
        "  }\n"
        "}\n"
        "function Write-UpdateState([string]$statePath, [hashtable]$data) {\n"
        "  $data['updated_at'] = (Get-Date).ToUniversalTime().ToString('o')\n"
        "  $tmp = \"$statePath.tmp.$PID\"\n"
        "  $json = $data | ConvertTo-Json -Depth 6\n"
        "  [System.IO.File]::WriteAllText($tmp, $json, (New-Object System.Text.UTF8Encoding($false)))\n"
        "  Move-Item -LiteralPath $tmp -Destination $statePath -Force\n"
        "}\n"
        "function Test-HasReparsePoint([string]$targetPath) {\n"
        "  if (-not (Test-Path -LiteralPath $targetPath)) { return $false }\n"
        "  $attr = [System.IO.File]::GetAttributes($targetPath)\n"
        "  if (($attr -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { return $true }\n"
        "  if ((Get-Item -LiteralPath $targetPath -Force).PSIsContainer) {\n"
        "    $stack = New-Object System.Collections.Stack\n"
        "    $stack.Push($targetPath)\n"
        "    while ($stack.Count -gt 0) {\n"
        "      $cur = $stack.Pop()\n"
        "      foreach ($item in @(Get-ChildItem -LiteralPath $cur -Force -ErrorAction SilentlyContinue)) {\n"
        "        $ia = [System.IO.File]::GetAttributes($item.FullName)\n"
        "        if (($ia -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { return $true }\n"
        "        if ($item.PSIsContainer) { $stack.Push($item.FullName) }\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "  return $false\n"
        "}\n"
        "function Remove-PathNoReparse([string]$targetPath) {\n"
        "  if (-not (Test-Path -LiteralPath $targetPath)) { return }\n"
        "  if (Test-HasReparsePoint $targetPath) { throw \"Reparse point/junction detectado en $targetPath\" }\n"
        "  Remove-Item -LiteralPath $targetPath -Recurse -Force\n"
        "}\n"
        "function Get-RelFileSet([string]$rootDir) {\n"
        "  $set = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)\n"
        "  $normRoot = [System.IO.Path]::GetFullPath($rootDir).TrimEnd('\\')\n"
        "  foreach ($f in @(Get-ChildItem -LiteralPath $normRoot -Recurse -File -Force)) {\n"
        "    $full = [System.IO.Path]::GetFullPath($f.FullName)\n"
        "    if ($full.StartsWith($normRoot + '\\', [System.StringComparison]::OrdinalIgnoreCase)) {\n"
        "      $rel = $full.Substring($normRoot.Length + 1).Replace('\\', '/')\n"
        "      [void]$set.Add($rel)\n"
        "    }\n"
        "  }\n"
        "  return $set\n"
        "}\n"
        "function Acquire-UpdateLock([string]$lockPath, [string]$updId, [string]$errLogPath) {\n"
        "  $fs = $null\n"
        "  try {\n"
        "    $fs = [System.IO.File]::Open($lockPath, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)\n"
        "    if ($fs.Length -gt 0) {\n"
        "      $buf = New-Object byte[] $fs.Length\n"
        "      [void]$fs.Read($buf, 0, $buf.Length)\n"
        "      $existingTxt = [System.Text.Encoding]::UTF8.GetString($buf).Trim()\n"
        "      if ($existingTxt) {\n"
        "        try {\n"
        "          $existing = $existingTxt | ConvertFrom-Json\n"
        "          $holderPid = [int]($existing.pid)\n"
        "          if ($holderPid -gt 0 -and $holderPid -ne $PID -and (Get-Process -Id $holderPid -ErrorAction SilentlyContinue)) {\n"
        "            $fs.Close()\n"
        "            Add-Content -Path $errLogPath -Value \"$(Get-Date -Format o) Otra actualización activa (PID $holderPid)\" -Encoding UTF8\n"
        "            return $null\n"
        "          }\n"
        "        } catch {}\n"
        "      }\n"
        "    }\n"
        "    $fs.SetLength(0)\n"
        "    $meta = @{ pid = $PID; owner = 'ps1'; update_id = $updId; created_at = (Get-Date).ToUniversalTime().ToString('o') } | ConvertTo-Json -Compress\n"
        "    $bytes = [System.Text.Encoding]::UTF8.GetBytes($meta)\n"
        "    $fs.Write($bytes, 0, $bytes.Length)\n"
        "    $fs.Flush()\n"
        "    return $fs\n"
        "  } catch {\n"
        "    if ($fs) { try { $fs.Close() } catch {} }\n"
        "    Add-Content -Path $errLogPath -Value \"$(Get-Date -Format o) Lock de actualización ocupado: $($_.Exception.Message)\" -Encoding UTF8\n"
        "    return $null\n"
        "  }\n"
        "}\n"
        "function Test-IsPeMz([string]$exePath) {\n"
        "  if (-not (Test-Path -LiteralPath $exePath)) { return $false }\n"
        "  $s = [System.IO.File]::OpenRead($exePath)\n"
        "  try {\n"
        "    $b = New-Object byte[] 2\n"
        "    $n = $s.Read($b, 0, 2)\n"
        "    return ($n -eq 2 -and $b[0] -eq 0x4D -and $b[1] -eq 0x5A)\n"
        "  } finally { $s.Close() }\n"
        "}\n"
    )


def _format_ps_relaunch_stmt(current_exe: Path, relaunch_args: Optional[list[str]] = None) -> str:
    if relaunch_args:
        arg_items = ", ".join(f"'{_ps_q(a)}'" for a in relaunch_args)
        return f"Start-Process -FilePath '{_ps_q(current_exe)}' -ArgumentList @({arg_items}) -PassThru"
    return f"Start-Process -FilePath '{_ps_q(current_exe)}' -PassThru"


def _build_exe_update_ps_script(
    pid: int,
    src_exe: Path,
    current_exe: Path,
    updates_dir: Path,
    *,
    relaunch: bool = True,
    supervise_startup: Optional[bool] = None,
    health_timeout_sec: int = UPDATE_HEALTH_TIMEOUT_SEC,
    expected_sha256: str = "",
    target_version: str = "",
    previous_version: str = APP_VERSION,
    update_id: str = "",
    relaunch_args: Optional[list[str]] = None,
) -> str:
    """Genera script PowerShell UTF-8 seguro con lock, backup, handshake supervisado y rollback."""
    err_log = updates_dir / "update_error.log"
    lock_file = updates_dir / UPDATE_LOCK_FILENAME
    state_file = updates_dir / UPDATE_STATE_FILENAME
    health_file = updates_dir / UPDATE_HEALTH_FILENAME
    bak_exe = current_exe.with_suffix(".exe.bak")
    app_dir = current_exe.parent
    do_supervise = bool(relaunch) if supervise_startup is None else bool(supervise_startup)
    uid = update_id or uuid.uuid4().hex[:12]
    sha_norm = (expected_sha256 or "").strip().lower()
    check_pe = bool(relaunch or sha_norm)
    relaunch_stmt = _format_ps_relaunch_stmt(current_exe, relaunch_args)
    relaunch_bool = "$true" if relaunch else "$false"
    supervise_bool = "$true" if do_supervise else "$false"
    check_pe_bool = "$true" if check_pe else "$false"
    return (
        "$ErrorActionPreference = 'Stop'\n"
        f"$pidToWait = {int(pid)}\n"
        f"$updatesDir = '{_ps_q(updates_dir)}'\n"
        f"$errLog = '{_ps_q(err_log)}'\n"
        f"$lockFile = '{_ps_q(lock_file)}'\n"
        f"$stateFile = '{_ps_q(state_file)}'\n"
        f"$healthFile = '{_ps_q(health_file)}'\n"
        f"$src = '{_ps_q(src_exe)}'\n"
        f"$dst = '{_ps_q(current_exe)}'\n"
        f"$bak = '{_ps_q(bak_exe)}'\n"
        f"$appDir = '{_ps_q(app_dir)}'\n"
        f"$updateId = '{_ps_q(uid)}'\n"
        f"$expectedSha = '{_ps_q(sha_norm)}'\n"
        f"$targetVersion = '{_ps_q(target_version)}'\n"
        f"$prevVersion = '{_ps_q(previous_version)}'\n"
        f"$doRelaunch = {relaunch_bool}\n"
        f"$doSupervise = {supervise_bool}\n"
        f"$checkPeMagic = {check_pe_bool}\n"
        f"$healthTimeoutSec = {max(3, int(health_timeout_sec))}\n"
        + _ps_common_helpers()
        + "$lockStream = Acquire-UpdateLock $lockFile $updateId $errLog\n"
        "if (-not $lockStream) { exit 2 }\n"
        "$backupReady = $false\n"
        "$installed = $false\n"
        "$healthyConfirmed = $false\n"
        "$proc = $null\n"
        "try {\n"
        "  if ((Test-HasReparsePoint $updatesDir) -or (Test-HasReparsePoint $appDir)) {\n"
        "    throw 'Reparse point/junction detectado en directorio de actualización o aplicación'\n"
        "  }\n"
        "  $exited = $false\n"
        "  if ($pidToWait -gt 0) {\n"
        "    for ($i = 0; $i -lt 50; $i++) {\n"
        "      if (-not (Get-Process -Id $pidToWait -ErrorAction SilentlyContinue)) { $exited = $true; break }\n"
        "      Start-Sleep -Milliseconds 400\n"
        "    }\n"
        "  } else { $exited = $true }\n"
        "  if (-not $exited) { throw \"Timeout esperando cierre de PID $pidToWait\" }\n"
        "  Start-Sleep -Milliseconds 300\n"
        "  if (-not (Test-Path -LiteralPath $src)) { throw \"Archivo de actualización ausente: $src\" }\n"
        "  if ($expectedSha) {\n"
        "    $actualSha = Get-FileSha256Hex $src\n"
        "    if ($actualSha -ne $expectedSha) { throw 'SHA-256 no coincide antes de aplicar EXE' }\n"
        "  }\n"
        "  if ($checkPeMagic -and -not (Test-IsPeMz $src)) { throw 'El ejecutable descargado no tiene cabecera PE válida (MZ)' }\n"
        "  Write-UpdateState $stateFile @{ update_id=$updateId; phase='backing_up'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; source_path=$src }\n"
        "  if (Test-Path -LiteralPath $bak) { Remove-Item -LiteralPath $bak -Force }\n"
        "  if (Test-Path -LiteralPath $dst) { Copy-Item -LiteralPath $dst -Destination $bak -Force; $backupReady = $true }\n"
        "  Write-UpdateState $stateFile @{ update_id=$updateId; phase='applying'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; source_path=$src; backup_dir=$bak }\n"
        "  for ($attempt = 0; $attempt -lt 6; $attempt++) {\n"
        "    try {\n"
        "      Copy-Item -LiteralPath $src -Destination $dst -Force\n"
        "      $installed = $true\n"
        "      break\n"
        "    } catch {\n"
        "      if ($attempt -eq 5) { throw }\n"
        "      Start-Sleep -Milliseconds 400\n"
        "    }\n"
        "  }\n"
        "  if ($doRelaunch) {\n"
        "    if (Test-Path -LiteralPath $healthFile) { Remove-Item -LiteralPath $healthFile -Force -ErrorAction SilentlyContinue }\n"
        "    Write-UpdateState $stateFile @{ update_id=$updateId; phase='pending_confirm'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; source_path=$src; backup_dir=$bak }\n"
        f"    $proc = {relaunch_stmt}\n"
        "    if ($doSupervise) {\n"
        "      $deadline = (Get-Date).AddSeconds($healthTimeoutSec)\n"
        "      while ((Get-Date) -lt $deadline) {\n"
        "        if (Test-HealthConfirmed $healthFile $updateId) {\n"
        "          $healthyConfirmed = $true\n"
        "          break\n"
        "        }\n"
        "        if ($proc -and $proc.HasExited) {\n"
        "          if (Test-HealthConfirmed $healthFile $updateId) {\n"
        "            $healthyConfirmed = $true\n"
        "            break\n"
        "          }\n"
        "          throw \"Nueva versión salió antes de confirmar salud (exit=$($proc.ExitCode))\"\n"
        "        }\n"
        "        Start-Sleep -Milliseconds 200\n"
        "      }\n"
        "      if (-not $healthyConfirmed) {\n"
        "        if (Test-HealthConfirmed $healthFile $updateId) {\n"
        "          $healthyConfirmed = $true\n"
        "        } else {\n"
        "          if ($proc -and -not $proc.HasExited) { try { Stop-Process -Id $proc.Id -Force } catch {} }\n"
        "          throw \"Timeout ($healthTimeoutSec s) esperando handshake de salud\"\n"
        "        }\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "} catch {\n"
        "  $errMsg = $_.Exception.Message\n"
        "  Add-Content -Path $errLog -Value \"$(Get-Date -Format o) Error aplicando EXE (rollback): $errMsg\" -Encoding UTF8\n"
        "  $rbErr = 0\n"
        "  if ($backupReady -and (Test-Path -LiteralPath $bak)) {\n"
        "    Write-UpdateState $stateFile @{ update_id=$updateId; phase='rolling_back'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; backup_dir=$bak; error=$errMsg }\n"
        "    try { Copy-Item -LiteralPath $bak -Destination $dst -Force } catch { $rbErr++ }\n"
        "    if ($rbErr -eq 0 -and (Test-Path -LiteralPath $dst)) {\n"
        "      Write-UpdateState $stateFile @{ update_id=$updateId; phase='rolled_back'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; backup_dir=$bak; error=$errMsg }\n"
        "      if ($doRelaunch) { try { Start-Process -FilePath $dst } catch {} }\n"
        "    } else {\n"
        "      Write-UpdateState $stateFile @{ update_id=$updateId; phase='rollback_incomplete'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; backup_dir=$bak; error=$errMsg }\n"
        "    }\n"
        "  } else {\n"
        "    Write-UpdateState $stateFile @{ update_id=$updateId; phase='failed'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; error=$errMsg }\n"
        "  }\n"
        "  exit 1\n"
        "} finally {\n"
        "  $canCleanupBackup = ($installed -and (-not $doSupervise -or $healthyConfirmed))\n"
        "  if ($canCleanupBackup) {\n"
        "    if ($healthyConfirmed) {\n"
        "      Write-UpdateState $stateFile @{ update_id=$updateId; phase='confirmed'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir }\n"
        "      Remove-Item -LiteralPath $healthFile -Force -ErrorAction SilentlyContinue\n"
        "    }\n"
        "    if (Test-Path -LiteralPath $bak) { Remove-Item -LiteralPath $bak -Force -ErrorAction SilentlyContinue }\n"
        "    if (Test-Path -LiteralPath $src) { Remove-Item -LiteralPath $src -Force -ErrorAction SilentlyContinue }\n"
        "    if ($healthyConfirmed) { Remove-Item -LiteralPath $stateFile -Force -ErrorAction SilentlyContinue }\n"
        "  }\n"
        "  if ($lockStream) { try { $lockStream.Close(); $lockStream.Dispose() } catch {} }\n"
        "  if (Test-Path -LiteralPath $lockFile) { Remove-Item -LiteralPath $lockFile -Force -ErrorAction SilentlyContinue }\n"
        "  if (Test-Path -LiteralPath $PSCommandPath) { Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue }\n"
        "}\n"
    )


def _build_zip_update_ps_script(
    pid: int,
    src_zip: Path,
    current_exe: Path,
    updates_dir: Path,
    *,
    relaunch: bool = True,
    supervise_startup: Optional[bool] = None,
    health_timeout_sec: int = UPDATE_HEALTH_TIMEOUT_SEC,
    expected_sha256: str = "",
    target_version: str = "",
    previous_version: str = APP_VERSION,
    update_id: str = "",
    relaunch_args: Optional[list[str]] = None,
) -> str:
    """Genera script PowerShell UTF-8 con lock, staging, backup completo, limpieza de obsoletos, handshake y rollback."""
    stage_dir = updates_dir / "stage_unzip"
    backup_dir = updates_dir / "backup_prev"
    err_log = updates_dir / "update_error.log"
    lock_file = updates_dir / UPDATE_LOCK_FILENAME
    state_file = updates_dir / UPDATE_STATE_FILENAME
    health_file = updates_dir / UPDATE_HEALTH_FILENAME
    manifest_name = INSTALLED_MANIFEST_FILENAME
    app_dir = current_exe.parent
    do_supervise = bool(relaunch) if supervise_startup is None else bool(supervise_startup)
    uid = update_id or uuid.uuid4().hex[:12]
    sha_norm = (expected_sha256 or "").strip().lower()
    check_pe = bool(relaunch or sha_norm)
    relaunch_stmt = _format_ps_relaunch_stmt(current_exe, relaunch_args)
    relaunch_bool = "$true" if relaunch else "$false"
    supervise_bool = "$true" if do_supervise else "$false"
    check_pe_bool = "$true" if check_pe else "$false"
    return (
        "$ErrorActionPreference = 'Stop'\n"
        f"$pidToWait = {int(pid)}\n"
        f"$updatesDir = '{_ps_q(updates_dir)}'\n"
        f"$srcZip = '{_ps_q(src_zip)}'\n"
        f"$stage = '{_ps_q(stage_dir)}'\n"
        f"$backup = '{_ps_q(backup_dir)}'\n"
        f"$appDir = '{_ps_q(app_dir)}'\n"
        f"$dst = '{_ps_q(current_exe)}'\n"
        f"$errLog = '{_ps_q(err_log)}'\n"
        f"$lockFile = '{_ps_q(lock_file)}'\n"
        f"$stateFile = '{_ps_q(state_file)}'\n"
        f"$healthFile = '{_ps_q(health_file)}'\n"
        f"$manifestName = '{_ps_q(manifest_name)}'\n"
        f"$updateId = '{_ps_q(uid)}'\n"
        f"$expectedSha = '{_ps_q(sha_norm)}'\n"
        f"$targetVersion = '{_ps_q(target_version)}'\n"
        f"$prevVersion = '{_ps_q(previous_version)}'\n"
        f"$doRelaunch = {relaunch_bool}\n"
        f"$doSupervise = {supervise_bool}\n"
        f"$checkPeMagic = {check_pe_bool}\n"
        f"$healthTimeoutSec = {max(3, int(health_timeout_sec))}\n"
        + _ps_common_helpers()
        + "$lockStream = Acquire-UpdateLock $lockFile $updateId $errLog\n"
        "if (-not $lockStream) { exit 2 }\n"
        "$backupReady = $false\n"
        "$installed = $false\n"
        "$healthyConfirmed = $false\n"
        "$newFiles = $null\n"
        "$backupFiles = $null\n"
        "$proc = $null\n"
        "try {\n"
        "  if ((Test-HasReparsePoint $updatesDir) -or (Test-HasReparsePoint $appDir)) {\n"
        "    throw 'Reparse point/junction detectado en directorio de actualización o aplicación'\n"
        "  }\n"
        "  $exited = $false\n"
        "  if ($pidToWait -gt 0) {\n"
        "    for ($i = 0; $i -lt 50; $i++) {\n"
        "      if (-not (Get-Process -Id $pidToWait -ErrorAction SilentlyContinue)) { $exited = $true; break }\n"
        "      Start-Sleep -Milliseconds 400\n"
        "    }\n"
        "  } else { $exited = $true }\n"
        "  if (-not $exited) { throw \"Timeout esperando cierre de PID $pidToWait\" }\n"
        "  Start-Sleep -Milliseconds 350\n"
        "  if (-not (Test-Path -LiteralPath $srcZip)) { throw \"Archivo ZIP de actualización ausente: $srcZip\" }\n"
        "  if ($expectedSha) {\n"
        "    $actualSha = Get-FileSha256Hex $srcZip\n"
        "    if ($actualSha -ne $expectedSha) { throw 'SHA-256 no coincide antes de extraer ZIP' }\n"
        "  }\n"
        "  Write-UpdateState $stateFile @{ update_id=$updateId; phase='staging'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; source_path=$srcZip; backup_dir=$backup }\n"
        "  Add-Type -AssemblyName System.IO.Compression.FileSystem\n"
        "  if (Test-Path -LiteralPath $stage) { Remove-PathNoReparse $stage }\n"
        "  [System.IO.Compression.ZipFile]::ExtractToDirectory($srcZip, $stage)\n"
        "  if (Test-HasReparsePoint $stage) { throw 'Reparse point detectado tras extracción en staging' }\n"
        "  $srcRoot = $stage\n"
        "  if (-not (Test-Path -LiteralPath (Join-Path $srcRoot 'Ailand.exe'))) {\n"
        "    $sub = Get-ChildItem -LiteralPath $stage -Directory | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'Ailand.exe') } | Select-Object -First 1\n"
        "    if ($sub) { $srcRoot = $sub.FullName }\n"
        "  }\n"
        "  $stageExe = Join-Path $srcRoot 'Ailand.exe'\n"
        "  if (-not (Test-Path -LiteralPath $stageExe)) { throw 'ZIP sin Ailand.exe tras extracción' }\n"
        "  if ($checkPeMagic -and -not (Test-IsPeMz $stageExe)) { throw 'Ailand.exe en staging no tiene cabecera PE válida (MZ)' }\n"
        "  $hadInternal = Test-Path -LiteralPath (Join-Path $appDir '_internal')\n"
        "  $srcHasInternal = Test-Path -LiteralPath (Join-Path $srcRoot '_internal')\n"
        "  if ($hadInternal -and -not $srcHasInternal) { throw 'Paquete incompleto: falta carpeta _internal' }\n"
        "  if ($srcHasInternal) {\n"
        "    $dllCnt = @(Get-ChildItem -LiteralPath (Join-Path $srcRoot '_internal') -Recurse -File | Where-Object { $_.Extension -in '.dll','.pyd' }).Count\n"
        "    if ($dllCnt -le 0) { throw 'Paquete incompleto: _internal sin DLLs/PYDs de runtime' }\n"
        "  }\n"
        "  Write-UpdateState $stateFile @{ update_id=$updateId; phase='backing_up'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; source_path=$srcZip; backup_dir=$backup }\n"
        "  if (Test-Path -LiteralPath $backup) { Remove-PathNoReparse $backup }\n"
        "  New-Item -ItemType Directory -Path $backup -Force | Out-Null\n"
        "  Get-ChildItem -LiteralPath $appDir -Force | ForEach-Object {\n"
        "    Copy-Item -LiteralPath $_.FullName -Destination $backup -Recurse -Force\n"
        "  }\n"
        "  if (-not (Test-Path -LiteralPath (Join-Path $backup 'Ailand.exe'))) { throw 'Backup incompleto (falta Ailand.exe)' }\n"
        "  $backupFiles = Get-RelFileSet $backup\n"
        "  $backupReady = $true\n"
        "  Write-UpdateState $stateFile @{ update_id=$updateId; phase='applying'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; source_path=$srcZip; backup_dir=$backup }\n"
        "  $newFiles = Get-RelFileSet $srcRoot\n"
        "  $appNorm = [System.IO.Path]::GetFullPath($appDir).TrimEnd('\\')\n"
        "  $manifestPath = Join-Path $appDir $manifestName\n"
        "  $oldTracked = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)\n"
        "  if (Test-Path -LiteralPath $manifestPath) {\n"
        "    try {\n"
        "      $oldObj = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json\n"
        "      $arr = if ($oldObj.files) { $oldObj.files } else { $oldObj }\n"
        "      foreach ($rf in @($arr)) { if ($rf) { [void]$oldTracked.Add(([string]$rf).Replace('\\', '/')) } }\n"
        "    } catch {}\n"
        "  }\n"
        "  for ($attempt = 0; $attempt -lt 6; $attempt++) {\n"
        "    try {\n"
        "      $srcNorm = [System.IO.Path]::GetFullPath($srcRoot).TrimEnd('\\')\n"
        "      foreach ($rel in $newFiles) {\n"
        "        $sFile = Join-Path $srcNorm ($rel.Replace('/', '\\'))\n"
        "        $dFile = Join-Path $appNorm ($rel.Replace('/', '\\'))\n"
        "        $dParent = Split-Path -Parent $dFile\n"
        "        if (-not (Test-Path -LiteralPath $dParent)) { New-Item -ItemType Directory -Path $dParent -Force | Out-Null }\n"
        "        Copy-Item -LiteralPath $sFile -Destination $dFile -Force\n"
        "      }\n"
        "      foreach ($oldRel in $oldTracked) {\n"
        "        if (-not $newFiles.Contains($oldRel) -and $oldRel -ne $manifestName -and -not $oldRel.StartsWith('..') -and -not [System.IO.Path]::IsPathRooted($oldRel)) {\n"
        "          $obsPath = [System.IO.Path]::GetFullPath((Join-Path $appNorm ($oldRel.Replace('/', '\\'))))\n"
        "          if ($obsPath.StartsWith($appNorm + '\\', [System.StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $obsPath)) {\n"
        "            Remove-Item -LiteralPath $obsPath -Force -ErrorAction SilentlyContinue\n"
        "          }\n"
        "        }\n"
        "      }\n"
        "      if ($srcHasInternal -and $hadInternal) {\n"
        "        $intDir = Join-Path $appNorm '_internal'\n"
        "        foreach ($f in @(Get-ChildItem -LiteralPath $intDir -Recurse -File -Force)) {\n"
        "          $fFull = [System.IO.Path]::GetFullPath($f.FullName)\n"
        "          $fRel = $fFull.Substring($appNorm.Length + 1).Replace('\\', '/')\n"
        "          if (-not $newFiles.Contains($fRel)) {\n"
        "            Remove-Item -LiteralPath $fFull -Force -ErrorAction SilentlyContinue\n"
        "          }\n"
        "        }\n"
        "        Get-ChildItem -LiteralPath $intDir -Recurse -Directory -Force | Sort-Object { $_.FullName.Length } -Descending | ForEach-Object {\n"
        "          if (@(Get-ChildItem -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue).Count -eq 0) {\n"
        "            Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue\n"
        "          }\n"
        "        }\n"
        "      }\n"
        "      $newManifest = @{ version=$targetVersion; update_id=$updateId; files=@($newFiles | Sort-Object) } | ConvertTo-Json -Depth 4\n"
        "      [System.IO.File]::WriteAllText($manifestPath, $newManifest, (New-Object System.Text.UTF8Encoding($false)))\n"
        "      $installed = $true\n"
        "      break\n"
        "    } catch {\n"
        "      if ($attempt -eq 5) { throw }\n"
        "      Start-Sleep -Milliseconds 400\n"
        "    }\n"
        "  }\n"
        "  if ($doRelaunch) {\n"
        "    if (Test-Path -LiteralPath $healthFile) { Remove-Item -LiteralPath $healthFile -Force -ErrorAction SilentlyContinue }\n"
        "    Write-UpdateState $stateFile @{ update_id=$updateId; phase='pending_confirm'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; source_path=$srcZip; backup_dir=$backup }\n"
        f"    $proc = {relaunch_stmt}\n"
        "    if ($doSupervise) {\n"
        "      $deadline = (Get-Date).AddSeconds($healthTimeoutSec)\n"
        "      while ((Get-Date) -lt $deadline) {\n"
        "        if (Test-HealthConfirmed $healthFile $updateId) {\n"
        "          $healthyConfirmed = $true\n"
        "          break\n"
        "        }\n"
        "        if ($proc -and $proc.HasExited) {\n"
        "          if (Test-HealthConfirmed $healthFile $updateId) {\n"
        "            $healthyConfirmed = $true\n"
        "            break\n"
        "          }\n"
        "          throw \"Nueva versión salió antes de confirmar salud (exit=$($proc.ExitCode))\"\n"
        "        }\n"
        "        Start-Sleep -Milliseconds 200\n"
        "      }\n"
        "      if (-not $healthyConfirmed) {\n"
        "        if (Test-HealthConfirmed $healthFile $updateId) {\n"
        "          $healthyConfirmed = $true\n"
        "        } else {\n"
        "          if ($proc -and -not $proc.HasExited) { try { Stop-Process -Id $proc.Id -Force } catch {} }\n"
        "          throw \"Timeout ($healthTimeoutSec s) esperando handshake de salud\"\n"
        "        }\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "} catch {\n"
        "  $errMsg = $_.Exception.Message\n"
        "  Add-Content -Path $errLog -Value \"$(Get-Date -Format o) Error aplicando ZIP (ejecutando rollback): $errMsg\" -Encoding UTF8\n"
        "  $rbErr = 0\n"
        "  if ($backupReady -and (Test-Path -LiteralPath $backup)) {\n"
        "    Write-UpdateState $stateFile @{ update_id=$updateId; phase='rolling_back'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; backup_dir=$backup; error=$errMsg }\n"
        "    $appNormRb = [System.IO.Path]::GetFullPath($appDir).TrimEnd('\\')\n"
        "    $bakNormRb = [System.IO.Path]::GetFullPath($backup).TrimEnd('\\')\n"
        "    if ($newFiles -and $backupFiles) {\n"
        "      foreach ($relNew in $newFiles) {\n"
        "        if (-not $backupFiles.Contains($relNew)) {\n"
        "          $rmTarget = Join-Path $appNormRb ($relNew.Replace('/', '\\'))\n"
        "          if (Test-Path -LiteralPath $rmTarget) { try { Remove-Item -LiteralPath $rmTarget -Force -ErrorAction Stop } catch { $rbErr++ } }\n"
        "        }\n"
        "      }\n"
        "    }\n"
        "    if ($backupFiles) {\n"
        "      foreach ($relBak in $backupFiles) {\n"
        "        $sBak = Join-Path $bakNormRb ($relBak.Replace('/', '\\'))\n"
        "        $dBak = Join-Path $appNormRb ($relBak.Replace('/', '\\'))\n"
        "        try {\n"
        "          $dp = Split-Path -Parent $dBak\n"
        "          if (-not (Test-Path -LiteralPath $dp)) { New-Item -ItemType Directory -Path $dp -Force | Out-Null }\n"
        "          Copy-Item -LiteralPath $sBak -Destination $dBak -Force -ErrorAction Stop\n"
        "        } catch { $rbErr++ }\n"
        "      }\n"
        "    }\n"
        "    if ($rbErr -eq 0 -and (Test-Path -LiteralPath $dst)) {\n"
        "      Write-UpdateState $stateFile @{ update_id=$updateId; phase='rolled_back'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; backup_dir=$backup; error=$errMsg }\n"
        "      if ($doRelaunch) { try { Start-Process -FilePath $dst } catch {} }\n"
        "    } else {\n"
        "      Write-UpdateState $stateFile @{ update_id=$updateId; phase='rollback_incomplete'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; backup_dir=$backup; error=\"$errMsg (errores_rollback=$rbErr)\" }\n"
        "    }\n"
        "  } else {\n"
        "    Write-UpdateState $stateFile @{ update_id=$updateId; phase='failed'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir; error=$errMsg }\n"
        "  }\n"
        "  exit 1\n"
        "} finally {\n"
        "  if (Test-Path -LiteralPath $stage) { try { Remove-PathNoReparse $stage } catch {} }\n"
        "  $canCleanupBackup = ($installed -and (-not $doSupervise -or $healthyConfirmed))\n"
        "  if ($canCleanupBackup) {\n"
        "    if ($healthyConfirmed) {\n"
        "      Write-UpdateState $stateFile @{ update_id=$updateId; phase='confirmed'; target_version=$targetVersion; previous_version=$prevVersion; app_dir=$appDir }\n"
        "      Remove-Item -LiteralPath $healthFile -Force -ErrorAction SilentlyContinue\n"
        "    }\n"
        "    if (Test-Path -LiteralPath $backup) { try { Remove-PathNoReparse $backup } catch {} }\n"
        "    if (Test-Path -LiteralPath $srcZip) { Remove-Item -LiteralPath $srcZip -Force -ErrorAction SilentlyContinue }\n"
        "    $metaSidecar = \"$srcZip.meta.json\"\n"
        "    if (Test-Path -LiteralPath $metaSidecar) { Remove-Item -LiteralPath $metaSidecar -Force -ErrorAction SilentlyContinue }\n"
        "    if ($healthyConfirmed) { Remove-Item -LiteralPath $stateFile -Force -ErrorAction SilentlyContinue }\n"
        "  }\n"
        "  if ($lockStream) { try { $lockStream.Close(); $lockStream.Dispose() } catch {} }\n"
        "  if (Test-Path -LiteralPath $lockFile) { Remove-Item -LiteralPath $lockFile -Force -ErrorAction SilentlyContinue }\n"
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
    manifest_url: str = ""


def find_release_manifest_url(assets: list[dict]) -> str:
    """Devuelve la URL de update_manifest.json si el release la publica."""
    if not isinstance(assets, list):
        return ""
    for a in assets:
        if not isinstance(a, dict):
            continue
        if str(a.get("name") or "").strip().lower() == "update_manifest.json":
            return str(a.get("browser_download_url") or "")
    return ""


def _verify_update_manifest(
    manifest_raw: bytes,
    expected_version: str,
    expected_asset: str,
    actual_sha256: str,
) -> tuple[bool, str]:
    """Valida metadatos estructurales del manifiesto de release contra versión, asset y SHA-256."""
    try:
        obj = json.loads(manifest_raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, TypeError) as exc:
        return False, f"Manifiesto de actualización inválido: {exc}"
    if not isinstance(obj, dict):
        return False, "Manifiesto de actualización con formato inesperado."
    m_ver = str(obj.get("version") or "").strip().lstrip("vV")
    e_ver = str(expected_version or "").strip().lstrip("vV")
    if not m_ver or (e_ver and m_ver != e_ver):
        return False, f"Versión de manifiesto no coincide ({m_ver!r} != {e_ver!r})."
    m_asset = str(obj.get("asset_name") or "").strip()
    if not m_asset or (expected_asset and m_asset.lower() != expected_asset.strip().lower()):
        return False, f"Artefacto de manifiesto no coincide ({m_asset!r} != {expected_asset!r})."
    m_sha = str(obj.get("sha256") or "").strip().lower()
    if not re.fullmatch(r"[a-f0-9]{64}", m_sha):
        return False, "Manifiesto sin hash SHA-256 válido."
    if actual_sha256 and not hmac.compare_digest(m_sha, actual_sha256.strip().lower()):
        return False, "SHA-256 del manifiesto no coincide con el artefacto descargado."
    sig = str(obj.get("signature") or "").strip()
    trust = "manifest_signed" if sig else "manifest_integrity_only"
    return True, trust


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
        self._applying = False
        self._latest_info: Optional[UpdateInfo] = None
        self._downloaded_path: str = ""
        self._downloaded_sha256: str = ""
        self._downloaded_version: str = ""
        self._downloaded_trust: str = ""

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
                manifest_url=find_release_manifest_url(data.get("assets") or []),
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

            actual_sha = _compute_file_sha256(tmp_dest)
            trust_level = "integrity_sha256_only"
            if info.manifest_url and _validate_github_https_url(info.manifest_url):
                try:
                    m_sc, m_raw = http_get_bytes(
                        info.manifest_url,
                        headers={"User-Agent": USER_AGENT},
                        timeout=10.0,
                        max_bytes=MAX_SHA256_BYTES,
                        url_validator=_validate_github_https_url,
                    )
                    if m_sc == 200:
                        m_ok, m_info = _verify_update_manifest(
                            m_raw, info.version, info.asset_name, actual_sha
                        )
                        if not m_ok:
                            raise RuntimeError(m_info)
                        trust_level = m_info
                except RuntimeError:
                    raise
                except Exception as exc:
                    log.debug("Manifiesto opcional no disponible (%s); se mantiene SHA-256.", exc)

            if tmp_dest.suffix.lower() == ".zip":
                is_onedir = getattr(sys, "frozen", False) and (Path(sys.executable).resolve().parent / "_internal").exists()
                zip_ok, zip_err = _validate_zip_archive_safe(
                    tmp_dest,
                    require_ailand_exe=True,
                    require_pe_magic=is_onedir,
                    require_onedir_layout=is_onedir,
                )
                if not zip_ok:
                    raise RuntimeError(zip_err)

            # Reemplazo atómico en Windows sin ventana intermedia de borrado.
            tmp_dest.replace(dest)
            try:
                _atomic_write_json(
                    Path(f"{dest}.meta.json"),
                    {
                        "sha256": actual_sha,
                        "version": info.version,
                        "asset_name": info.asset_name,
                        "trust_level": trust_level,
                        "verified_at": _utc_now_iso(),
                    },
                )
            except OSError:
                pass
            with self._lock:
                self._downloaded_path = str(dest)
                self._downloaded_sha256 = actual_sha
                self._downloaded_version = info.version
                self._downloaded_trust = trust_level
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
        """Reemplaza el binario congelado con lock, anti-TOCTOU, backup, arranque supervisado y rollback."""
        src = Path(downloaded_path)
        if not src.exists():
            return False, "No se encontró el archivo descargado."

        with self._lock:
            if self._applying:
                return False, "Ya hay una actualización en progreso."
            self._applying = True
            expected_sha = self._downloaded_sha256 if self._downloaded_path == str(src) else ""
            target_ver = self._downloaded_version if self._downloaded_path == str(src) else ""

        try:
            if is_update_in_progress(UPDATES_DIR):
                return False, "Ya hay una actualización en progreso."

            # Anti-TOCTOU: re-verificar SHA-256 contra metadatos de descarga antes de aplicar.
            meta_obj = _read_json_safe(Path(f"{src}.meta.json"))
            if not expected_sha and isinstance(meta_obj, dict):
                expected_sha = str(meta_obj.get("sha256") or "").strip().lower()
            if not target_ver and isinstance(meta_obj, dict):
                target_ver = str(meta_obj.get("version") or "").strip()
            if expected_sha:
                actual_sha = _compute_file_sha256(src)
                if not hmac.compare_digest(actual_sha, expected_sha.lower()):
                    return False, "El archivo descargado fue alterado (SHA-256 no coincide)."

            if not getattr(sys, "frozen", False):
                try:
                    os.startfile(str(UPDATES_DIR))
                except Exception:
                    pass
                return False, f"Descargado en {src.name} (ejecuta desde Ailand.exe para auto-reemplazo)."

            current_exe = Path(sys.executable).resolve()
            UPDATES_DIR.mkdir(parents=True, exist_ok=True)
            ok_u, reason_u = _assert_no_reparse_points(UPDATES_DIR)
            if not ok_u:
                return False, reason_u
            if _is_reparse_point(current_exe.parent):
                return False, f"Directorio de instalación no seguro (reparse point): {current_exe.parent}"

            pid = os.getpid()
            update_id = uuid.uuid4().hex[:12]
            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)

            if src.suffix.lower() == ".exe":
                pe_ok, pe_info = _verify_pe_and_authenticode(src)
                if not pe_ok:
                    return False, pe_info
                write_update_state(
                    {
                        "update_id": update_id,
                        "phase": "scheduled",
                        "target_version": target_ver,
                        "previous_version": APP_VERSION,
                        "app_dir": str(current_exe.parent),
                        "source_path": str(src),
                        "backup_dir": str(current_exe.with_suffix(".exe.bak")),
                    },
                    UPDATES_DIR,
                )
                ps_path = UPDATES_DIR / "apply_exe_update.ps1"
                ps_script = _build_exe_update_ps_script(
                    pid,
                    src,
                    current_exe,
                    UPDATES_DIR,
                    relaunch=True,
                    supervise_startup=True,
                    expected_sha256=expected_sha,
                    target_version=target_ver,
                    previous_version=APP_VERSION,
                    update_id=update_id,
                )
                ps_path.write_text(ps_script, encoding="utf-8-sig")
                subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
                    creationflags=creation,
                    env=_clean_win_ps_env(),
                )
                return True, "Aplicando actualización supervisada y reiniciando Ailand..."

            if src.suffix.lower() == ".zip":
                is_onedir = (current_exe.parent / "_internal").exists()
                zip_ok, zip_err = _validate_zip_archive_safe(
                    src,
                    require_ailand_exe=True,
                    require_pe_magic=True,
                    require_onedir_layout=is_onedir,
                )
                if not zip_ok:
                    return False, zip_err
                write_update_state(
                    {
                        "update_id": update_id,
                        "phase": "scheduled",
                        "target_version": target_ver,
                        "previous_version": APP_VERSION,
                        "app_dir": str(current_exe.parent),
                        "source_path": str(src),
                        "backup_dir": str(UPDATES_DIR / "backup_prev"),
                    },
                    UPDATES_DIR,
                )
                ps_path = UPDATES_DIR / "apply_zip_update.ps1"
                ps_script = _build_zip_update_ps_script(
                    pid,
                    src,
                    current_exe,
                    UPDATES_DIR,
                    relaunch=True,
                    supervise_startup=True,
                    expected_sha256=expected_sha,
                    target_version=target_ver,
                    previous_version=APP_VERSION,
                    update_id=update_id,
                )
                ps_path.write_text(ps_script, encoding="utf-8-sig")
                subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
                    creationflags=creation,
                    env=_clean_win_ps_env(),
                )
                return True, "Extrayendo actualización supervisada y reiniciando Ailand..."

            try:
                os.startfile(str(src.parent))
            except Exception:
                pass
            return False, f"Paquete descargado en {src.name}."
        finally:
            with self._lock:
                self._applying = False
