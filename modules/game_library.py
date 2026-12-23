"""Escáner local de biblioteca Steam y Epic Games para listar los juegos con carátula."""

from __future__ import annotations

import json
import logging
import os
import re
import time
import winreg
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import quote

log = logging.getLogger("ailand.game_library")

_IGNORED_APPIDS = {"228980", "431960", "1007", "1070560", "1391110", "1493710", "1628350"}
_IGNORED_NAME_MARKERS = (
    "redistributable",
    "steamworks common",
    "proton ",
    "steam linux runtime",
    "wallpaper engine",
    "dedicated server",
)
_KV_RE = re.compile(r'"([^"]+)"\s+"([^"]*)"')
_VDF_PATH_RE = re.compile(r'"path"\s+"([^"]+)"', re.IGNORECASE)


@dataclass
class GameEntry:
    appid: str
    title: str
    playtime_minutes: int
    last_played: int
    cover_path: str
    launch_uri: str
    store: str = "steam"

    @property
    def playtime_label(self) -> str:
        hrs = self.playtime_minutes / 60.0
        if hrs >= 10.0:
            return f"{hrs:.0f} h"
        if hrs >= 1.0:
            return f"{hrs:.1f} h"
        if self.playtime_minutes > 0:
            return f"{self.playtime_minutes} min"
        if self.store == "epic":
            return "Epic Games"
        return "Reciente" if self.last_played > 0 else "Instalado"


def parse_steam_localconfig_playtimes(text: str) -> dict[str, tuple[int, int]]:
    """Extrae {appid: (playtime_minutes, last_played)} desde localconfig.vdf de Steam."""
    out: dict[str, tuple[int, int]] = {}
    if not text:
        return out

    lines = text.splitlines()
    stack: list[str] = []
    pending_key: Optional[str] = None
    cur_app: Optional[str] = None
    cur_pt = 0
    cur_lp = 0
    apps_depth: Optional[int] = None

    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if s == "{":
            key = pending_key or ""
            pending_key = None
            stack.append(key)
            if apps_depth is None and key.lower() == "apps" and len(stack) >= 2 and stack[-2].lower() == "steam":
                apps_depth = len(stack)
            elif apps_depth is not None and len(stack) == apps_depth + 1 and key.isdigit():
                cur_app = key
                cur_pt = 0
                cur_lp = 0
            continue
        if s == "}":
            if apps_depth is not None and len(stack) == apps_depth + 1 and cur_app is not None:
                prev_pt, prev_lp = out.get(cur_app, (0, 0))
                out[cur_app] = (max(prev_pt, cur_pt), max(prev_lp, cur_lp))
                cur_app = None
            elif apps_depth is not None and len(stack) == apps_depth:
                apps_depth = None
            if stack:
                stack.pop()
            pending_key = None
            continue

        m = _KV_RE.match(s)
        if m:
            k, v = m.group(1), m.group(2)
            pending_key = None
            if cur_app is not None and len(stack) == (apps_depth or -1) + 1:
                kl = k.lower()
                if kl == "playtime":
                    try:
                        cur_pt = max(0, int(v))
                    except ValueError:
                        pass
                elif kl == "lastplayed":
                    try:
                        cur_lp = max(0, int(v))
                    except ValueError:
                        pass
            continue

        if s.startswith('"') and s.endswith('"') and len(s) >= 2:
            pending_key = s[1:-1]

    return out


def _get_steam_root() -> Optional[Path]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, "SteamPath")
            p = Path(str(val).strip())
            if p.exists():
                return p
    except OSError:
        pass
    fallback = Path(r"C:\Program Files (x86)\Steam")
    return fallback if fallback.exists() else None


def _get_steam_libraries(steam_root: Path) -> list[Path]:
    libs: list[Path] = []
    seen: set[str] = set()

    def _add(base: Path) -> None:
        sa = base / "steamapps" if base.name.lower() != "steamapps" else base
        try:
            key = str(sa.resolve()).lower()
            if sa.exists() and sa.is_dir() and key not in seen:
                seen.add(key)
                libs.append(sa)
        except OSError:
            pass

    _add(steam_root)
    vdf = steam_root / "steamapps" / "libraryfolders.vdf"
    if vdf.exists():
        try:
            raw = vdf.read_text(encoding="utf-8", errors="ignore")
            for m in _VDF_PATH_RE.finditer(raw):
                _add(Path(m.group(1).replace("\\\\", "\\")))
        except OSError:
            pass
    return libs


def _find_cover_art(steam_root: Path, appid: str) -> str:
    cache_dir = steam_root / "appcache" / "librarycache"
    if not cache_dir.exists():
        return ""
    priority_names = (
        "library_600x900_2x.jpg",
        "library_600x900.jpg",
        "library_capsule_2x.jpg",
        "library_capsule.jpg",
        "header.jpg",
        "library_hero.jpg",
    )
    app_dir = cache_dir / appid
    if app_dir.is_dir():
        search_dirs = [app_dir]
        try:
            for child in app_dir.iterdir():
                if child.is_dir():
                    search_dirs.append(child)
        except OSError:
            pass
        # Prioridad estricta por calidad/formato en raíz y subcarpetas hash de Steam
        for name in priority_names:
            for sdir in search_dirs:
                cand = sdir / name
                if cand.is_file():
                    return str(cand)
        # Fallback: elegir la imagen más grande que no sea blur/logo/icon
        best_path = ""
        best_size = 0
        for sdir in search_dirs:
            try:
                for item in sdir.iterdir():
                    if not item.is_file():
                        continue
                    low_name = item.name.lower()
                    if item.suffix.lower() not in (".jpg", ".jpeg", ".png"):
                        continue
                    if any(tok in low_name for tok in ("blur", "logo", "icon")):
                        continue
                    try:
                        sz = item.stat().st_size
                    except OSError:
                        continue
                    if sz > best_size:
                        best_size = sz
                        best_path = str(item)
            except OSError:
                continue
        if best_path:
            return best_path
    for legacy in (
        f"{appid}_library_600x900_2x.jpg",
        f"{appid}_library_600x900.jpg",
        f"{appid}_library_capsule.jpg",
        f"{appid}_header.jpg",
    ):
        cand = cache_dir / legacy
        if cand.is_file():
            return str(cand)
    return ""


def _scan_epic_games() -> list[GameEntry]:
    """Escanea juegos instalados de Epic Games Launcher desde ProgramData\\Manifests."""
    prog_data = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    manifests_dir = prog_data / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    if not manifests_dir.is_dir():
        return []

    entries: list[GameEntry] = []
    seen: set[str] = set()
    try:
        item_files = sorted(manifests_dir.glob("*.item"))
    except OSError:
        return []

    for mf in item_files:
        try:
            data = json.loads(mf.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        if data.get("bIsIncompleteInstall"):
            continue
        app_name = str(data.get("AppName") or "").strip()
        main_app = str(data.get("MainGameAppName") or app_name).strip()
        title = str(data.get("DisplayName") or "").strip()
        ns = str(data.get("CatalogNamespace") or "").strip()
        item_id = str(data.get("CatalogItemId") or "").strip()
        if not app_name or not title or app_name != main_app:
            continue
        if any(marker in title.lower() for marker in _IGNORED_NAME_MARKERS):
            continue
        if app_name in seen:
            continue
        seen.add(app_name)
        if ns and item_id:
            uri = (
                f"com.epicgames.launcher://apps/{quote(ns)}%3A{quote(item_id)}%3A{quote(app_name)}"
                "?action=launch&silent=true"
            )
        else:
            uri = f"com.epicgames.launcher://apps/{quote(app_name)}?action=launch&silent=true"
        entries.append(
            GameEntry(
                appid=f"epic:{app_name}",
                title=title,
                playtime_minutes=0,
                last_played=0,
                cover_path="",
                launch_uri=uri,
                store="epic",
            )
        )
    return entries


class GameLibraryScanner:
    """Obtiene los juegos instalados más jugados en Steam y Epic Games (caché en memoria de 5 min)."""

    def __init__(self, cache_ttl_sec: float = 300.0) -> None:
        self._cache_ttl_sec = max(10.0, float(cache_ttl_sec))
        self._cached_at = 0.0
        self._cached_games: list[GameEntry] = []

    def get_top_games(self, limit: int = 8, force_refresh: bool = False) -> list[GameEntry]:
        now = time.monotonic()
        if not force_refresh and self._cached_games and (now - self._cached_at) < self._cache_ttl_sec:
            return self._cached_games[:limit]

        entries: list[GameEntry] = []
        steam_root = _get_steam_root()
        if steam_root is not None:
            playtimes: dict[str, tuple[int, int]] = {}
            try:
                cfgs = sorted(
                    (steam_root / "userdata").glob("*/config/localconfig.vdf"),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                if cfgs:
                    raw_cfg = cfgs[0].read_text(encoding="utf-8", errors="ignore")
                    playtimes = parse_steam_localconfig_playtimes(raw_cfg)
            except OSError:
                pass

            seen_ids: set[str] = set()
            for sdir in _get_steam_libraries(steam_root):
                try:
                    manifests = sorted(sdir.glob("appmanifest_*.acf"))
                except OSError:
                    continue
                for mf in manifests:
                    try:
                        raw = mf.read_text(encoding="utf-8", errors="ignore")
                    except OSError:
                        continue
                    kv = dict(_KV_RE.findall(raw))
                    appid = kv.get("appid", "").strip()
                    title = kv.get("name", "").strip()
                    if not appid or not title or appid in seen_ids or appid in _IGNORED_APPIDS:
                        continue
                    low_title = title.lower()
                    if any(marker in low_title for marker in _IGNORED_NAME_MARKERS):
                        continue
                    seen_ids.add(appid)

                    pt_min, cfg_lp = playtimes.get(appid, (0, 0))
                    try:
                        mf_lp = int(kv.get("LastPlayed", "0") or 0)
                    except ValueError:
                        mf_lp = 0
                    last_played = max(cfg_lp, mf_lp)
                    cover = _find_cover_art(steam_root, appid)
                    entries.append(
                        GameEntry(
                            appid=appid,
                            title=title,
                            playtime_minutes=pt_min,
                            last_played=last_played,
                            cover_path=cover,
                            launch_uri=f"steam://rungameid/{appid}",
                            store="steam",
                        )
                    )

        entries.extend(_scan_epic_games())
        entries.sort(key=lambda g: (g.playtime_minutes, g.last_played, g.title.lower()), reverse=True)
        self._cached_games = entries
        self._cached_at = now
        return entries[:limit]


def launch_game(entry: GameEntry) -> bool:
    try:
        os.startfile(entry.launch_uri)
        return True
    except Exception as exc:
        log.warning("No se pudo iniciar juego %s: %s", entry.title, exc)
        return False
