"""Monitor dinámico de descargas (Chrome/Edge/Opera/Firefox y Steam) con 0% CPU en reposo."""

from __future__ import annotations

import ctypes
import logging
import re
import time
import winreg
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

log = logging.getLogger("ailand.downloads")

_PARTIAL_SUFFIXES = (".crdownload", ".part", ".tmp", ".opdownload")
_IGNORE_FILES = {"desktop.ini", "thumbs.db"}
_POLL_ACTIVE_MS = 250
_ACF_RE = re.compile(r'"([^"]+)"\s+"([^"]*)"')
_VDF_PATH_RE = re.compile(r'"path"\s+"([^"]+)"', re.IGNORECASE)

_FILE_SHARE_ALL = 0x00000001 | 0x00000002 | 0x00000004  # READ | WRITE | DELETE
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_NORMAL = 0x80
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

_kernel32_dl = ctypes.WinDLL("kernel32", use_last_error=True)
_shell32_dl = ctypes.WinDLL("shell32", use_last_error=True)
_ole32_dl = ctypes.WinDLL("ole32", use_last_error=True)

_kernel32_dl.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_kernel32_dl.CreateFileW.restype = wintypes.HANDLE

_kernel32_dl.GetFileSizeEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_int64)]
_kernel32_dl.GetFileSizeEx.restype = wintypes.BOOL

_kernel32_dl.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32_dl.CloseHandle.restype = wintypes.BOOL


class _KNOWN_GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


_FOLDERID_DOWNLOADS = _KNOWN_GUID(
    0x374DE290,
    0x123F,
    0x4565,
    (ctypes.c_ubyte * 8)(*bytes.fromhex("916439C4925E467B")),
)


def get_known_downloads_dir() -> Path:
    """Resuelve FOLDERID_Downloads vía SHGetKnownFolderPath (con fallback seguro)."""
    try:
        ptr = wintypes.LPWSTR()
        _shell32_dl.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_KNOWN_GUID),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.LPWSTR),
        ]
        _shell32_dl.SHGetKnownFolderPath.restype = ctypes.c_long
        _ole32_dl.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        _ole32_dl.CoTaskMemFree.restype = None

        hr = _shell32_dl.SHGetKnownFolderPath(ctypes.byref(_FOLDERID_DOWNLOADS), 0, None, ctypes.byref(ptr))
        if hr == 0 and ptr:
            try:
                resolved = Path(ptr.value)
                if resolved.exists():
                    return resolved
            finally:
                _ole32_dl.CoTaskMemFree(ptr)
    except Exception:
        pass
    return Path.home() / "Downloads"


def get_live_file_size(path: Path) -> int:
    """Lee bytes escritos en tiempo real mediante CreateFileW + GetFileSizeEx sin caché obsoleta de os.stat()."""
    h = _kernel32_dl.CreateFileW(
        str(path),
        0,
        _FILE_SHARE_ALL,
        None,
        _OPEN_EXISTING,
        _FILE_ATTRIBUTE_NORMAL,
        None,
    )
    if h and h != _INVALID_HANDLE_VALUE:
        try:
            sz = ctypes.c_int64(0)
            if _kernel32_dl.GetFileSizeEx(h, ctypes.byref(sz)):
                return max(0, int(sz.value))
        finally:
            _kernel32_dl.CloseHandle(h)
    try:
        return max(0, int(path.stat().st_size))
    except OSError:
        return 0


@dataclass
class DownloadProgress:
    source: str  # "chrome" | "steam"
    name: str
    progress: Optional[float]  # 0.0..1.0 o None si es indeterminado
    downloaded_mb: float
    total_mb: float
    speed_mbps: float
    active: bool = True
    completed: bool = False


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


class _PROCESSENTRY32W_DL(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class _IO_COUNTERS_DL(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


_kernel32_dl.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32_dl.OpenProcess.restype = wintypes.HANDLE
_kernel32_dl.GetProcessIoCounters.argtypes = [wintypes.HANDLE, ctypes.POINTER(_IO_COUNTERS_DL)]
_kernel32_dl.GetProcessIoCounters.restype = wintypes.BOOL
_kernel32_dl.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32_dl.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32_dl.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W_DL)]
_kernel32_dl.Process32FirstW.restype = wintypes.BOOL
_kernel32_dl.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W_DL)]
_kernel32_dl.Process32NextW.restype = wintypes.BOOL


def _find_steam_pid() -> Optional[int]:
    snap = _kernel32_dl.CreateToolhelp32Snapshot(0x00000002, 0)
    if not snap or snap == _INVALID_HANDLE_VALUE:
        return None
    try:
        pe = _PROCESSENTRY32W_DL()
        pe.dwSize = ctypes.sizeof(_PROCESSENTRY32W_DL)
        if not _kernel32_dl.Process32FirstW(snap, ctypes.byref(pe)):
            return None
        while True:
            if str(pe.szExeFile).lower() == "steam.exe":
                return int(pe.th32ProcessID)
            if not _kernel32_dl.Process32NextW(snap, ctypes.byref(pe)):
                break
    finally:
        _kernel32_dl.CloseHandle(snap)
    return None


def get_steam_io_write_bytes(cached_pid: Optional[int] = None) -> tuple[Optional[int], Optional[int]]:
    """Lee WriteTransferCount en tiempo real de steam.exe para progreso entre flushes de .acf."""
    for candidate in (cached_pid, None):
        pid = candidate if candidate is not None else _find_steam_pid()
        if not pid:
            continue
        h = _kernel32_dl.OpenProcess(0x1000, False, int(pid))
        if not h:
            continue
        try:
            cnt = _IO_COUNTERS_DL()
            if _kernel32_dl.GetProcessIoCounters(h, ctypes.byref(cnt)):
                return pid, int(cnt.WriteTransferCount)
        finally:
            _kernel32_dl.CloseHandle(h)
    return None, None


def compute_steam_live_metrics(
    acf_downloaded: int,
    acf_to_download: int,
    acf_staged: int,
    acf_to_stage: int,
    accum_io_write: int,
) -> tuple[Optional[float], float, float]:
    """Combina los contadores del .acf de Steam con I/O en vivo de steam.exe."""
    acc = max(0, int(accum_io_write))
    dl_cur = max(0, int(acf_downloaded))
    dl_tot = max(0, int(acf_to_download))
    st_cur = max(0, int(acf_staged))
    st_tot = max(0, int(acf_to_stage))

    if st_tot > 0:
        live_st = min(st_tot, st_cur + acc)
        done = dl_tot > 0 and dl_cur >= dl_tot and st_cur >= st_tot
        prog = 1.0 if done else max(0.0, min(0.995, live_st / float(st_tot)))
        scale_ratio = (dl_tot / float(st_tot)) if dl_tot > 0 else 1.0
        dl_bytes = (dl_tot * prog) if dl_tot > 0 else float(live_st)
        return prog, round(dl_bytes / (1024.0 * 1024.0), 1), scale_ratio

    if dl_tot > 0:
        live_dl = min(dl_tot, dl_cur + acc)
        prog = 1.0 if dl_cur >= dl_tot else max(0.0, min(0.995, live_dl / float(dl_tot)))
        return prog, round(live_dl / (1024.0 * 1024.0), 1), 1.0

    return None, round(acc / (1024.0 * 1024.0), 1), 1.0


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
    """Detecta descargas activas en navegadores y Steam (250ms activo, 0% en reposo/Gamer)."""

    download_updated = Signal(object)  # Optional[DownloadProgress]
    file_downloaded = Signal(str)      # Ruta final de descarga completada en Descargas
    steam_download_completed = Signal(str, str)  # appid, game_name

    def __init__(
        self,
        downloads_dir: Optional[Path] = None,
        steam_dirs: Optional[list[Path]] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._downloads_dir = downloads_dir or get_known_downloads_dir()
        self._steam_dirs = steam_dirs if steam_dirs is not None else discover_steam_libraries()
        self._suspended = False

        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._on_dir_changed)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(_POLL_ACTIVE_MS)
        self._poll_timer.timeout.connect(self._scan_active)

        self._completed_clear_timer = QTimer(self)
        self._completed_clear_timer.setSingleShot(True)
        self._completed_clear_timer.timeout.connect(self._clear_completed_banner)

        self._known_files: set[str] = set()
        self._emitted_files: set[str] = set()
        self._prev_sample: dict[str, tuple[int, float]] = {}
        self._speed_ema: dict[str, float] = {}
        self._steam_pid: Optional[int] = None
        self._steam_io: dict[str, dict[str, int]] = {}
        self._active_steam_apps: dict[str, str] = {}
        self._current_progress: Optional[DownloadProgress] = None
        self._completed_until: float = 0.0

        self._setup_watchers()

    @property
    def is_suspended(self) -> bool:
        return self._suspended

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
                dl_sub = sd / "downloading"
                if dl_sub.exists() and dl_sub.is_dir():
                    watch_paths.append(str(dl_sub))
        if watch_paths:
            self._watcher.addPaths(watch_paths)

    def set_game_suspended(self, suspended: bool) -> None:
        sus = bool(suspended)
        if self._suspended == sus:
            return
        self._suspended = sus
        if self._suspended:
            self._poll_timer.stop()
            self._completed_clear_timer.stop()
            self._completed_until = 0.0
            self._prev_sample.clear()
            self._speed_ema.clear()
            self._steam_io.clear()
            self._active_steam_apps.clear()
            self._steam_pid = None
            dirs = self._watcher.directories()
            if dirs:
                self._watcher.removePaths(dirs)
            if self._current_progress is not None:
                self._current_progress = None
                self.download_updated.emit(None)
        else:
            self._setup_watchers()
            self._scan_active()

    def stop(self) -> None:
        self._poll_timer.stop()
        self._completed_clear_timer.stop()
        self._steam_io.clear()
        self._active_steam_apps.clear()
        self._steam_pid = None
        dirs = self._watcher.directories()
        if dirs:
            self._watcher.removePaths(dirs)

    def _clear_completed_banner(self) -> None:
        self._completed_until = 0.0
        if self._current_progress is not None and self._current_progress.completed:
            self._current_progress = None
            self.download_updated.emit(None)

    def _on_dir_changed(self, _path: str) -> None:
        if self._suspended:
            return
        self._check_completed_downloads()
        self._scan_active()

    def _check_completed_downloads(self) -> None:
        if not self._downloads_dir.exists():
            return
        now_files: set[str] = set()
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
                    continue
                now_files.add(str(p))
            except OSError:
                continue

        new_files = sorted(now_files - self._known_files)
        for sp in new_files:
            p = Path(sp)
            size = get_live_file_size(p)
            if size <= 0:
                continue
            self._known_files.add(sp)
            if sp not in self._emitted_files:
                self._emitted_files.add(sp)
                done_dl = DownloadProgress(
                    source="chrome",
                    name=p.name,
                    progress=1.0,
                    downloaded_mb=round(size / (1024.0 * 1024.0), 1),
                    total_mb=round(size / (1024.0 * 1024.0), 1),
                    speed_mbps=0.0,
                    active=True,
                    completed=True,
                )
                self._current_progress = done_dl
                self._completed_until = time.monotonic() + 2.2
                self.download_updated.emit(done_dl)
                self._completed_clear_timer.start(2200)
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
                    best_size = get_live_file_size(p)
        except OSError:
            return None

        if best_file is None:
            return None
        key = f"chrome:{best_file.name}"
        speed_mbps = self._compute_speed_mbps(key, best_size, now)
        clean_name = best_file.name
        for suf in _PARTIAL_SUFFIXES:
            if clean_name.lower().endswith(suf):
                clean_name = clean_name[: -len(suf)]
                break
        if clean_name.lower().startswith("unconfirmed "):
            clean_name = "Descarga navegador"
        return DownloadProgress(
            source="chrome",
            name=clean_name or "Descarga navegador",
            progress=None,
            downloaded_mb=round(best_size / (1024.0 * 1024.0), 1),
            total_mb=0.0,
            speed_mbps=speed_mbps,
            active=True,
            completed=False,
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
                appid = str(parsed["appid"])
                dl_sub_active = bool(appid and (sdir / "downloading" / appid).exists())

                dl_active = b_dl_tot > 0 and b_dl_cur < b_dl_tot
                st_active = flags != 4 and b_st_tot > 0 and b_st_cur < b_st_tot
                if flags == 4 and not dl_active:
                    continue
                if not dl_active and not st_active and not (flags != 4 and dl_sub_active):
                    continue

                pid, io_w = get_steam_io_write_bytes(self._steam_pid)
                self._steam_pid = pid
                entry = self._steam_io.get(appid)
                if entry is None:
                    entry = {
                        "acf_dl": b_dl_cur,
                        "acf_st": b_st_cur,
                        "accum_w": 0,
                        "last_w": int(io_w) if io_w is not None else -1,
                    }
                    self._steam_io[appid] = entry
                else:
                    if b_dl_cur != entry["acf_dl"] or b_st_cur != entry["acf_st"]:
                        entry["acf_dl"] = b_dl_cur
                        entry["acf_st"] = b_st_cur
                        entry["accum_w"] = 0
                        if io_w is not None:
                            entry["last_w"] = int(io_w)
                    elif io_w is not None:
                        lw = entry["last_w"]
                        if lw >= 0 and io_w >= lw:
                            entry["accum_w"] += int(io_w - lw)
                        entry["last_w"] = int(io_w)

                prog, dl_mb, _scale = compute_steam_live_metrics(
                    b_dl_cur,
                    b_dl_tot,
                    b_st_cur,
                    b_st_tot,
                    entry["accum_w"],
                )
                virtual_bytes = int(round(dl_mb * 1024.0 * 1024.0))
                key = f"steam:{appid}"
                speed_mbps = self._compute_speed_mbps(key, virtual_bytes, now)
                tot_b = b_dl_tot if b_dl_tot > 0 else b_st_tot
                game_title = str(parsed["name"])
                if appid:
                    self._active_steam_apps[appid] = game_title
                return DownloadProgress(
                    source="steam",
                    name=game_title,
                    progress=prog,
                    downloaded_mb=dl_mb,
                    total_mb=round(tot_b / (1024.0 * 1024.0), 1),
                    speed_mbps=speed_mbps,
                    active=True,
                    completed=False,
                )
        return None

    def _check_completed_steam_downloads(self) -> None:
        if not self._active_steam_apps:
            return
        for appid, saved_name in list(self._active_steam_apps.items()):
            for sdir in self._steam_dirs:
                acf = sdir / f"appmanifest_{appid}.acf"
                if not acf.exists():
                    continue
                try:
                    parsed = parse_steam_acf(acf.read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    continue
                if not parsed:
                    continue
                flags = int(parsed["state_flags"])
                b_dl_tot = int(parsed["bytes_to_download"])
                b_dl_cur = int(parsed["bytes_downloaded"])
                if flags == 4 and (b_dl_tot == 0 or b_dl_cur >= b_dl_tot):
                    self._active_steam_apps.pop(appid, None)
                    self.steam_download_completed.emit(appid, str(parsed["name"] or saved_name))
                    break

    def _compute_speed_mbps(self, key: str, current_bytes: int, now: float) -> float:
        prev = self._prev_sample.get(key)
        self._prev_sample[key] = (current_bytes, now)
        if prev is None:
            return self._speed_ema.get(key, 0.0)
        dt = now - prev[1]
        if dt <= 0.05:
            return self._speed_ema.get(key, 0.0)
        delta_b = max(0, current_bytes - prev[0])
        inst = (delta_b / (1024.0 * 1024.0)) / dt
        old = self._speed_ema.get(key, inst)
        ema = old * 0.55 + inst * 0.45 if delta_b > 0 else old * 0.80
        self._speed_ema[key] = round(ema, 1)
        return self._speed_ema[key]

    def _scan_active(self) -> None:
        if self._suspended:
            return
        self._check_completed_downloads()
        now = time.monotonic()
        steam_active = self._scan_steam_download(now)
        if steam_active is None:
            self._check_completed_steam_downloads()
        active = steam_active or self._scan_chrome_download(now)

        if active is not None:
            self._completed_clear_timer.stop()
            self._completed_until = 0.0
            if not self._poll_timer.isActive():
                self._poll_timer.start()
            self._current_progress = active
            self.download_updated.emit(active)
        else:
            if self._poll_timer.isActive():
                self._poll_timer.stop()
            self._prev_sample.clear()
            self._speed_ema.clear()
            self._steam_io.clear()
            if self._completed_until > now and self._current_progress is not None and self._current_progress.completed:
                return
            if self._current_progress is not None:
                self._current_progress = None
                self.download_updated.emit(None)
