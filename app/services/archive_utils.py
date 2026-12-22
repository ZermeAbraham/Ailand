"""Utilidades seguras para extracción de archivos ZIP."""

from __future__ import annotations

import logging
import shutil
import threading
import zipfile
from pathlib import Path
from typing import Optional

log = logging.getLogger("ailand.archive_utils")

MAX_ZIP_EXTRACT_FILES = 500
MAX_ZIP_EXTRACT_BYTES = 512 * 1024 * 1024


def extract_zip_safely(zip_path: Path, cancel_event: Optional[threading.Event] = None) -> Optional[Path]:
    """Extrae un archivo ZIP en una subcarpeta segura previniendo Zip Slip, zip-bombs y bloqueos UI."""
    if not zip_path.exists() or not zip_path.is_file():
        return None
    target_dir = zip_path.parent / zip_path.stem
    idx = 1
    while target_dir.exists() and any(target_dir.iterdir()):
        target_dir = zip_path.parent / f"{zip_path.stem}_{idx}"
        idx += 1
    target_dir.mkdir(parents=True, exist_ok=True)
    target_root = target_dir.resolve()

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_EXTRACT_FILES:
                log.warning("ZIP excede límite de archivos (%s)", len(infos))
                return None
            total_uncompressed = 0
            for info in infos:
                total_uncompressed += max(0, int(info.file_size))
                if total_uncompressed > MAX_ZIP_EXTRACT_BYTES:
                    log.warning("ZIP excede límite de tamaño descomprimido")
                    return None
                dest = (target_root / info.filename).resolve()
                if dest != target_root and target_root not in dest.parents:
                    log.warning("ZIP rechazado por ruta insegura (Zip Slip): %s", info.filename)
                    return None
            for info in infos:
                if cancel_event is not None and cancel_event.is_set():
                    shutil.rmtree(target_dir, ignore_errors=True)
                    return None
                dest = (target_root / info.filename).resolve()
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(dest, "wb") as dst:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            dst.close()
                            shutil.rmtree(target_dir, ignore_errors=True)
                            return None
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        dst.write(chunk)
        return target_dir
    except Exception as exc:
        shutil.rmtree(target_dir, ignore_errors=True)
        log.warning("Error extrayendo ZIP (%s): %s", zip_path, exc)
        return None
