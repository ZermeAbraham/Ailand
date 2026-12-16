"""Monitor ligero de descargas (Chrome/Firefox y Steam) con 0% CPU en reposo."""

from __future__ import annotations

import logging
import re
import time
import winreg
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

log = logging.getLogger("ailand.downloads")

_PARTIAL_SUFFIXES = (".crdownload", ".part", ".tmp")
_IGNORE_FILES = {"desktop.ini", "thumbs.db"}
_POLL_ACTIVE_MS = 750
_ACF_RE = re.compile(r'"([^"]+)"\s+"([^"]*)"')
_VDF_PATH_RE = re.compile(r'"path"\s+"([^"]+)"', re.IGNORECASE)


@dataclass
class DownloadProgress:
    source: str  # "chrome" | "steam"
    name: str
    progress: Optional[float]  # 0.0..1.0 o None si es indeterminado
    downloaded_mb: float
    total_mb: float
    speed_mbps: float
    active: bool = True


def parse_steam_acf(text: str) -> Optional[dict[str, object]]:
    """Extrae metadatos de descarga de un appmanifest_*.acf de Steam."""
    if not text:
        return None
    kv: dict[str, str] = {}
    for m in _ACF_RE.finditer(text):
        key = m.group(1).strip()
        if key not in kv:
            kv[key] = m.group(2).strip()
    appid = kv.get("appid", "")
    name = kv.get("name", "")
    if not appid and not name:
        return None

    def _to_int(val: str) -> int:
        try:
            return max(0, int(val))
        except (TypeError, ValueError):
            return 0

    return {
        "appid": appid,
        "name": name or f"Steam App {appid}",
        "state_flags": _to_int(kv.get("StateFlags", "4")),
        "bytes_to_download": _to_int(kv.get("BytesToDownload", "0")),
        "bytes_downloaded": _to_int(kv.get("BytesDownloaded", "0")),
        "bytes_to_stage": _to_int(kv.get("BytesToStage", "0")),
        "bytes_staged": _to_int(kv.get("BytesStaged", "0")),
    }


def discover_steam_libraries() -> list[Path]:
    """Localiza carpetas steamapps configuradas en Steam sin escanear discos."""
    libs: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        try:
            sa = p / "steamapps" if p.name.lower() != "steamapps" else p
            key = str(sa.resolve()).lower()
            if sa.exists() and sa.is_dir() and key not in seen:
                seen.add(key)
                libs.append(sa)
        except OSError:
            pass

    steam_root: Optional[Path] = None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, "SteamPath")
            if str(val).strip():
                steam_root = Path(str(val).strip())
    except OSError:
        steam_root = None

    if steam_root is None:
        default_steam = Path(r"C:\Program Files (x86)\Steam")
        if default_steam.exists():
            steam_root = default_steam

    if steam_root is not None:
        _add(steam_root)
        vdf = steam_root / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            try:
                raw = vdf.read_text(encoding="utf-8", errors="ignore")
                for m in _VDF_PATH_RE.finditer(raw):
                    folder_str = m.group(1).replace("\\\\", "\\")
                    _add(Path(folder_str))
            except OSError:
                pass
    return libs


class DownloadMonitorService(QObject):
    """Detecta descargas activas en Chrome y Steam con 0% CPU cuando no hay descargas."""

    download_updated = Signal(object)  # Optional[DownloadProgress]
    file_downloaded = Signal(str)      # Ruta final de descarga completada en Descargas

    def __init__(
        self,
        downloads_dir: Optional[Path] = None,
        steam_dirs: Optional[list[Path]] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._downloads_dir = downloads_dir or (Path.home() / "Downloads")
        self._steam_dirs = steam_dirs if steam_dirs is not None else discover_steam_libraries()
        self._suspended = False

        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._on_dir_changed)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(_POLL_ACTIVE_MS)
        self._poll_timer.timeout.connect(self._scan_active)

        self._known_files: set[str] = set()
        self._emitted_files: set[str] = set()
        self._had_partial = False
        self._last_partial_mono = 0.0
        self._prev_sample: dict[str, tuple[int, float]] = {}
        self._current_progress: Optional[DownloadProgress] = None

        self._setup_watchers()

    def _setup_watchers(self) -> None:
        watch_paths: list[str] = []
        if self._downloads_dir.exists() and self._downloads_dir.is_dir():
            watch_paths.append(str(self._downloads_dir))
            try:
                for p in self._downloads_dir.iterdir():
                    if p.is_file():
                        self._known_files.add(str(p))
            except OSError:
                pass
        for sd in self._steam_dirs:
            if sd.exists() and sd.is_dir():
                watch_paths.append(str(sd))
        if watch_paths:
            self._watcher.addPaths(watch_paths)

    def set_game_suspended(self, suspended: bool) -> None:
        self._suspended = bool(suspended)
        if self._suspended:
            self._poll_timer.stop()
            if self._current_progress is not None:
                self._current_progress = None
                self.download_updated.emit(None)
        else:
            self._scan_active()

    def stop(self) -> None:
        self._poll_timer.stop()
        dirs = self._watcher.directories()
        if dirs:
            self._watcher.removePaths(dirs)

    def _on_dir_changed(self, path: str) -> None:
        if self._suspended:
            return
        self._check_completed_downloads()
        self._scan_active()

    def _check_completed_downloads(self) -> None:
        if not self._downloads_dir.exists():
            return
        now_files: set[str] = set()
        partials_now = False
        try:
            entries = list(self._downloads_dir.iterdir())
        except OSError:
            return

        for p in entries:
            try:
                if not p.is_file():
                    continue
                low_name = p.name.lower()
                if low_name in _IGNORE_FILES or low_name.startswith("."):
                    continue
                if any(low_name.endswith(suf) for suf in _PARTIAL_SUFFIXES):
                    partials_now = True
                    continue
                sp = str(p)
                now_files.add(sp)
            except OSError:
                continue

        if partials_now:
            self._had_partial = True
            self._last_partial_mono = time.monotonic()

        new_files = sorted(now_files - self._known_files)
        for sp in new_files:
            p = Path(sp)
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
            if size <= 0:
                continue
            self._known_files.add(sp)
            if sp not in self._emitted_files:
                self._emitted_files.add(sp)
                self.file_downloaded.emit(sp)

        self._known_files &= now_files

    def _scan_chrome_download(self, now: float) -> Optional[DownloadProgress]:
        if not self._downloads_dir.exists():
            return None
        best_file: Optional[Path] = None
        best_size = -1
        best_mtime = 0.0
        try:
            for p in self._downloads_dir.iterdir():
                if not p.is_file():
                    continue
                low = p.name.lower()
                if not any(low.endswith(suf) for suf in _PARTIAL_SUFFIXES):
                    continue
                st = p.stat()
                if st.st_mtime >= best_mtime:
                    best_mtime = st.st_mtime
                    best_file = p
                    best_size = int(st.st_size)
        except OSError:
            return None

        if best_file is None:
            return None
        self._had_partial = True
        self._last_partial_mono = now
        key = f"chrome:{best_file.name}"
        speed_mbps = self._compute_speed_mbps(key, best_size, now)
        clean_name = best_file.name
        for suf in _PARTIAL_SUFFIXES:
            if clean_name.lower().endswith(suf):
                clean_name = clean_name[: -len(suf)]
                break
        if clean_name.lower().startswith("unconfirmed "):
            clean_name = "Descarga Chrome"
        return DownloadProgress(
            source="chrome",
            name=clean_name or "Descarga Chrome",
            progress=None,
            downloaded_mb=round(best_size / (1024.0 * 1024.0), 1),
            total_mb=0.0,
            speed_mbps=speed_mbps,
            active=True,
        )

    def _scan_steam_download(self, now: float) -> Optional[DownloadProgress]:
        for sdir in self._steam_dirs:
            if not sdir.exists():
                continue
            try:
                acfs = sorted(sdir.glob("appmanifest_*.acf"))
            except OSError:
                continue
            for acf in acfs:
                try:
                    raw = acf.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                parsed = parse_steam_acf(raw)
                if not parsed:
                    continue
                flags = int(parsed["state_flags"])
                b_dl_tot = int(parsed["bytes_to_download"])
                b_dl_cur = int(parsed["bytes_downloaded"])
                b_st_tot = int(parsed["bytes_to_stage"])
                b_st_cur = int(parsed["bytes_staged"])

                dl_active = b_dl_tot > 0 and b_dl_cur < b_dl_tot
                st_active = flags != 4 and b_st_tot > 0 and b_st_cur < b_st_tot
                if flags == 4 and not dl_active:
                    continue
                if not dl_active and not st_active:
                    continue

                if dl_active:
                    cur_b, tot_b = b_dl_cur, b_dl_tot
                else:
                    cur_b, tot_b = b_st_cur, b_st_tot

                key = f"steam:{parsed['appid']}"
                speed_mbps = self._compute_speed_mbps(key, cur_b, now)
                prog = max(0.0, min(1.0, cur_b / max(1, tot_b)))
                return DownloadProgress(
                    source="steam",
                    name=str(parsed["name"]),
                    progress=prog,
                    downloaded_mb=round(cur_b / (1024.0 * 1024.0), 1),
                    total_mb=round(tot_b / (1024.0 * 1024.0), 1),
                    speed_mbps=speed_mbps,
                    active=True,
                )
        return None

    def _compute_speed_mbps(self, key: str, current_bytes: int, now: float) -> float:
        prev = self._prev_sample.get(key)
        self._prev_sample[key] = (current_bytes, now)
        if prev is None:
            return 0.0
        dt = now - prev[1]
        if dt <= 0.05:
            return 0.0
        delta_b = max(0, current_bytes - prev[0])
        return round((delta_b / (1024.0 * 1024.0)) / dt, 1)

    def _scan_active(self) -> None:
        if self._suspended:
            return
        self._check_completed_downloads()
        now = time.monotonic()
        active = self._scan_steam_download(now) or self._scan_chrome_download(now)

        if active is not None:
            if not self._poll_timer.isActive():
                self._poll_timer.start()
            self._current_progress = active
            self.download_updated.emit(active)
        else:
            if self._poll_timer.isActive():
                self._poll_timer.stop()
            self._prev_sample.clear()
            if self._current_progress is not None:
                self._current_progress = None
                self.download_updated.emit(None)
