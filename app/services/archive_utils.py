"""Utilidades seguras para extracción de archivos ZIP (anti Zip Slip, Zip Bomb, symlinks y junctions)."""

from __future__ import annotations

import ctypes
import logging
import os
import shutil
import threading
import zipfile
from ctypes import wintypes
from pathlib import Path
from typing import Optional

log = logging.getLogger("ailand.archive_utils")

MAX_ZIP_EXTRACT_FILES = 500
MAX_ZIP_EXTRACT_BYTES = 512 * 1024 * 1024
MAX_ZIP_ENTRY_BYTES = 200 * 1024 * 1024
MAX_ZIP_EXTRACT_RATIO = 100.0
_RATIO_CHECK_MIN_BYTES = 1024 * 1024
_MAX_ZIP_PATH_LEN = 240
_READ_CHUNK_BYTES = 65536
_INVALID_WIN_CHARS = frozenset(':*?"<>|')
_RESERVED_WIN_NAMES: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF


def _is_reparse_point(path: Path) -> bool:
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


def _validate_zip_entry(info: zipfile.ZipInfo) -> tuple[bool, str]:
    raw_name = info.filename
    name = raw_name.replace("\\", "/")
    if not name or name.startswith("/") or "\x00" in name:
        return False, f"Entrada ZIP inválida: {raw_name}"
    if len(name) > _MAX_ZIP_PATH_LEN:
        return False, f"Ruta demasiado larga en ZIP: {raw_name[:80]}"
    if len(name) >= 2 and name[1] == ":" and name[0].isalpha():
        return False, f"Ruta absoluta en ZIP: {raw_name}"
    parts = [p for p in name.split("/") if p]
    if ".." in parts:
        return False, f"Zip Slip detectado: {raw_name}"
    for seg in parts:
        if any(ch in _INVALID_WIN_CHARS for ch in seg):
            return False, f"Caracteres inválidos en ZIP: {raw_name}"
        stem = seg.split(".", 1)[0].rstrip(" ").upper()
        if stem in _RESERVED_WIN_NAMES:
            return False, f"Nombre reservado Windows en ZIP: {raw_name}"
    if info.flag_bits & 0x1:
        return False, f"Entrada cifrada no permitida en ZIP: {raw_name}"
    unix_mode = (info.external_attr >> 16) & 0o170000
    if unix_mode not in (0, 0o100000, 0o040000):
        return False, f"Symlink o archivo especial no permitido en ZIP: {raw_name}"
    if info.file_size < 0 or info.compress_size < 0:
        return False, f"Tamaño inválido en entrada ZIP: {raw_name}"
    if info.file_size > MAX_ZIP_ENTRY_BYTES:
        return False, f"Entrada ZIP excede límite por archivo: {raw_name}"
    if info.file_size >= _RATIO_CHECK_MIN_BYTES:
        ratio = float(info.file_size) / float(max(1, info.compress_size))
        if ratio > MAX_ZIP_EXTRACT_RATIO:
            return False, f"Relación de compresión sospechosa ({ratio:.1f}x): {raw_name}"
    return True, ""


def extract_zip_safely(zip_path: Path, cancel_event: Optional[threading.Event] = None) -> Optional[Path]:
    """Extrae un archivo ZIP previniendo Zip Slip, Zip Bombs reales, symlinks, junctions y nombres reservados."""
    if not zip_path.exists() or not zip_path.is_file():
        return None
    if _is_reparse_point(zip_path) or _is_reparse_point(zip_path.parent):
        log.warning("ZIP rechazado por reparse point/junction en origen: %s", zip_path)
        return None

    target_dir = zip_path.parent / zip_path.stem
    idx = 1
    while target_dir.exists() and (not _is_reparse_point(target_dir)) and any(target_dir.iterdir()):
        target_dir = zip_path.parent / f"{zip_path.stem}_{idx}"
        idx += 1
    if target_dir.exists() and _is_reparse_point(target_dir):
        log.warning("ZIP rechazado por reparse point/junction en destino: %s", target_dir)
        return None

    target_dir.mkdir(parents=True, exist_ok=True)
    target_root = target_dir.resolve()

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_EXTRACT_FILES:
                log.warning("ZIP excede límite de archivos (%s)", len(infos))
                shutil.rmtree(target_dir, ignore_errors=True)
                return None
            declared_total = 0
            for info in infos:
                ok_entry, err_entry = _validate_zip_entry(info)
                if not ok_entry:
                    log.warning("ZIP rechazado por ruta insegura (Zip Slip): %s (%s)", info.filename, err_entry)
                    shutil.rmtree(target_dir, ignore_errors=True)
                    return None
                declared_total += int(info.file_size)
                if declared_total > MAX_ZIP_EXTRACT_BYTES:
                    log.warning("ZIP excede límite de tamaño descomprimido")
                    shutil.rmtree(target_dir, ignore_errors=True)
                    return None
                dest = (target_root / info.filename).resolve()
                if dest != target_root and target_root not in dest.parents:
                    log.warning("ZIP rechazado por ruta insegura (Zip Slip): %s", info.filename)
                    shutil.rmtree(target_dir, ignore_errors=True)
                    return None

            actual_total = 0
            for info in infos:
                if cancel_event is not None and cancel_event.is_set():
                    shutil.rmtree(target_dir, ignore_errors=True)
                    return None
                dest = (target_root / info.filename).resolve()
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                if _is_reparse_point(dest.parent):
                    log.warning("ZIP rechazado por junction en carpeta destino: %s", dest.parent)
                    shutil.rmtree(target_dir, ignore_errors=True)
                    return None
                entry_actual = 0
                with zf.open(info, "r") as src, open(dest, "wb") as dst:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            dst.close()
                            shutil.rmtree(target_dir, ignore_errors=True)
                            return None
                        chunk = src.read(_READ_CHUNK_BYTES)
                        if not chunk:
                            break
                        entry_actual += len(chunk)
                        actual_total += len(chunk)
                        if entry_actual > MAX_ZIP_ENTRY_BYTES or actual_total > MAX_ZIP_EXTRACT_BYTES:
                            log.warning("ZIP rechazado por Zip Bomb real: %s", info.filename)
                            dst.close()
                            shutil.rmtree(target_dir, ignore_errors=True)
                            return None
                        dst.write(chunk)
                if entry_actual >= _RATIO_CHECK_MIN_BYTES:
                    actual_ratio = float(entry_actual) / float(max(1, info.compress_size))
                    if actual_ratio > MAX_ZIP_EXTRACT_RATIO:
                        log.warning("ZIP rechazado por ratio real excesivo (%.1fx): %s", actual_ratio, info.filename)
                        shutil.rmtree(target_dir, ignore_errors=True)
                        return None
        return target_dir
    except Exception as exc:
        shutil.rmtree(target_dir, ignore_errors=True)
        log.warning("Error extrayendo ZIP (%s): %s", zip_path, exc)
        return None
