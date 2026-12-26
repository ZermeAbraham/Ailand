"""Gestor de persistencia SQLite thread-safe para Ailand."""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from app.config import DB_PATH, MAX_CLIPBOARD_IMAGES, MAX_CLIPBOARD_TEXTS, ensure_directories

log = logging.getLogger("ailand.storage")

_SCHEMA_USER_VERSION = 2


class SchemaVersionError(RuntimeError):
    """Error lanzado cuando la BD SQLite tiene una versión de esquema superior a la soportada."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_unlink_paths(paths: list[str]) -> None:
    for raw in paths:
        if not raw:
            continue
        try:
            Path(raw).unlink(missing_ok=True)
        except OSError:
            pass


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _verify_sqlite_file(path: Path) -> bool:
    """Verifica de forma aislada si un archivo SQLite pasa PRAGMA quick_check."""
    if not path.is_file():
        return False
    conn = None
    try:
        conn = sqlite3.connect(str(path), timeout=5.0)
        rows = conn.execute("PRAGMA quick_check;").fetchall()
        return len(rows) == 1 and str(rows[0][0]).lower() == "ok"
    except sqlite3.Error:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def _migration_v1(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL,
            note TEXT DEFAULT ''
        )
        """
    )


def _migration_v2(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL,
            note TEXT DEFAULT ''
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_calendar_range ON calendar_events(start_iso, end_iso)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_gemini_created ON gemini_messages(created_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_lyrics_updated ON lyrics_cache(updated_at)"
    )


_MIGRATIONS: dict[int, tuple[str, Callable[[sqlite3.Connection], None]]] = {
    1: ("base_schema_tracking", _migration_v1),
    2: ("performance_indexes_and_migrations_log", _migration_v2),
}


class StorageManager:
    """Almacenamiento SQLite en modo WAL protegido con RLock para uso seguro entre hilos."""

    def __init__(self, db_path: Path | None = None) -> None:
        ensure_directories()
        self.db_path = Path(db_path) if db_path else DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = self._open_and_initialize_conn()

    def _open_and_initialize_conn(self) -> sqlite3.Connection:
        existed_before = self.db_path.exists() and self.db_path.stat().st_size > 0
        conn = None
        try:
            conn = self._connect_with_pragmas(self.db_path)
            rows = conn.execute("PRAGMA quick_check;").fetchall()
            healthy = len(rows) == 1 and str(rows[0][0]).lower() == "ok"
            if not healthy:
                raise sqlite3.DatabaseError(f"quick_check failed: {rows[:3]}")
        except sqlite3.DatabaseError as exc:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
                conn = None
            log.warning("Base SQLite corrupta o ilegible (%s); ejecutando recuperación controlada.", exc)
            self._recover_corrupt_db()
            conn = self._connect_with_pragmas(self.db_path)
            existed_before = False

        with self._lock:
            self._conn = conn
            row = conn.execute("PRAGMA user_version;").fetchone()
            cur_ver = int(row[0] or 0) if row is not None else 0
            if cur_ver > _SCHEMA_USER_VERSION:
                conn.close()
                raise SchemaVersionError(
                    f"Versión de esquema SQLite ({cur_ver}) superior a la soportada "
                    f"({_SCHEMA_USER_VERSION}). Actualiza Ailand para evitar pérdida de datos."
                )
            self._create_tables()
            if cur_ver < _SCHEMA_USER_VERSION:
                if existed_before and cur_ver > 0:
                    try:
                        bak_path = self.db_path.with_name(f"{self.db_path.name}.bak.v{cur_ver}")
                        self.create_backup(bak_path, max_backups=3)
                    except sqlite3.Error as exc:
                        log.warning("No se pudo crear backup previo a migración v%d: %s", cur_ver, exc)
                self._run_migrations(cur_ver, _SCHEMA_USER_VERSION)
            return conn

    @staticmethod
    def _connect_with_pragmas(path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            conn.execute("PRAGMA foreign_keys=ON;")
            return conn
        except BaseException:
            try:
                conn.close()
            except sqlite3.Error:
                pass
            raise

    def _recover_corrupt_db(self) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        corrupt_copy = self.db_path.with_name(f"{self.db_path.name}.corrupt.{ts}")
        for suffix in ("", "-wal", "-shm"):
            p = Path(f"{self.db_path}{suffix}")
            if p.exists():
                dst = Path(f"{corrupt_copy}{suffix}")
                try:
                    shutil.move(str(p), str(dst))
                except OSError as exc:
                    log.warning("No se pudo apartar archivo corrupto %s: %s", p, exc)

        # Buscar respaldo válido más reciente (*.bak*)
        candidates = sorted(
            self.db_path.parent.glob(f"{self.db_path.name}.bak*"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for cand in candidates:
            if _verify_sqlite_file(cand):
                try:
                    shutil.copy2(str(cand), str(self.db_path))
                    log.info("Base SQLite restaurada desde backup válido: %s", cand.name)
                    return
                except OSError as exc:
                    log.warning("No se pudo restaurar backup %s: %s", cand, exc)
        log.info("Sin backup SQLite válido previo; se creará una nueva base limpia.")

    def _run_migrations(self, from_ver: int, target_ver: int) -> None:
        for ver in range(from_ver + 1, target_ver + 1):
            mig = _MIGRATIONS.get(ver)
            if mig is None:
                continue
            note, fn = mig
            try:
                fn(self._conn)
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO schema_migrations(version, applied_at, note)
                    VALUES (?, ?, ?)
                    """,
                    (ver, _now_iso(), note),
                )
                self._conn.execute(f"PRAGMA user_version = {int(ver)};")
                self._conn.commit()
            except BaseException:
                try:
                    if self._conn.in_transaction:
                        self._conn.rollback()
                except sqlite3.Error:
                    pass
                raise

    def get_schema_version(self) -> int:
        with self._lock:
            self._ensure_open()
            row = self._conn.execute("PRAGMA user_version;").fetchone()
            return int(row[0] or 0) if row is not None else 0

    def create_backup(self, backup_path: Path | None = None, *, max_backups: int = 3) -> Path:
        """Crea un respaldo consistente en caliente usando la API nativa backup() de SQLite."""
        with self._lock:
            self._ensure_open()
            if backup_path is None:
                ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                dest = self.db_path.with_name(f"{self.db_path.name}.bak.{ts}")
            else:
                dest = Path(backup_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(f".tmp_{dest.name}")
            dst_conn = None
            try:
                dst_conn = sqlite3.connect(str(tmp), timeout=10.0)
                self._conn.backup(dst_conn)
                dst_conn.close()
                dst_conn = None
                tmp.replace(dest)
            finally:
                if dst_conn is not None:
                    try:
                        dst_conn.close()
                    except sqlite3.Error:
                        pass
                if tmp.exists():
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:
                        pass
            if max_backups > 0:
                baks = sorted(
                    self.db_path.parent.glob(f"{self.db_path.name}.bak.*"),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                for old_bak in baks[max_backups:]:
                    try:
                        old_bak.unlink(missing_ok=True)
                    except OSError:
                        pass
            return dest

    def prune_stale_caches(
        self,
        *,
        max_lyrics: int = 200,
        max_weather_age_days: int = 14,
        max_past_events_days: int = 90,
    ) -> dict[str, int]:
        """Poda cachés antiguas y eventos externos viejos sin tocar ajustes, tareas ni fijados."""
        now = datetime.now(timezone.utc)
        weather_cutoff = (now - timedelta(days=max(1, int(max_weather_age_days)))).isoformat(timespec="seconds")
        event_cutoff = (now - timedelta(days=max(1, int(max_past_events_days)))).isoformat(timespec="seconds")
        removed = {"lyrics": 0, "weather": 0, "events": 0}
        with self._transaction():
            cur_l = self._conn.execute(
                """
                DELETE FROM lyrics_cache
                WHERE cache_key NOT IN (
                    SELECT cache_key FROM lyrics_cache ORDER BY updated_at DESC LIMIT ?
                )
                """,
                (max(10, int(max_lyrics)),),
            )
            removed["lyrics"] = int(cur_l.rowcount or 0)
            cur_w = self._conn.execute(
                "DELETE FROM weather_cache WHERE updated_at < ?",
                (weather_cutoff,),
            )
            removed["weather"] = int(cur_w.rowcount or 0)
            cur_e = self._conn.execute(
                "DELETE FROM calendar_events WHERE source != 'local' AND end_iso < ?",
                (event_cutoff,),
            )
            removed["events"] = int(cur_e.rowcount or 0)
        return removed

    def cleanup_orphan_clipboard_files(self, images_dir: Path) -> int:
        """Elimina archivos clip_*.png huérfanos no referenciados en clipboard_items."""
        if not images_dir.exists():
            return 0
        referenced = {Path(p).resolve() for p in self.list_clipboard_image_paths()}
        removed = 0
        for f in images_dir.glob("clip_*.png"):
            try:
                if f.resolve() not in referenced:
                    f.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                pass
        return removed

    def _create_tables(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS todos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'media',
                completed INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                completed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS calendar_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uid TEXT,
                title TEXT NOT NULL,
                start_iso TEXT NOT NULL,
                end_iso TEXT NOT NULL,
                location TEXT DEFAULT '',
                description TEXT DEFAULT '',
                source TEXT NOT NULL DEFAULT 'local',
                all_day INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS clipboard_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_type TEXT NOT NULL,
                content_text TEXT DEFAULT '',
                image_path TEXT DEFAULT '',
                content_hash TEXT NOT NULL,
                width INTEGER DEFAULT 0,
                height INTEGER DEFAULT 0,
                pinned INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_clip_hash ON clipboard_items(content_hash);
            CREATE INDEX IF NOT EXISTS idx_clip_created ON clipboard_items(created_at DESC);

            CREATE TABLE IF NOT EXISTS lyrics_cache (
                cache_key TEXT PRIMARY KEY,
                synced_lrc TEXT DEFAULT '',
                plain_lyrics TEXT DEFAULT '',
                offset_ms INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS weather_cache (
                cache_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS gemini_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                text TEXT NOT NULL,
                model TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def _ensure_open(self) -> None:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed StorageManager database.")

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        with self._lock:
            self._ensure_open()
            try:
                yield
                self._conn.commit()
            except BaseException:
                try:
                    if self._conn.in_transaction:
                        self._conn.rollback()
                except sqlite3.Error:
                    pass
                raise

    @property
    def is_closed(self) -> bool:
        with self._lock:
            return self._closed

    def check_integrity(self) -> tuple[bool, str]:
        """Ejecuta PRAGMA quick_check sobre la base de datos."""
        with self._lock:
            self._ensure_open()
            try:
                rows = self._conn.execute("PRAGMA quick_check;").fetchall()
                if len(rows) == 1 and str(rows[0][0]).lower() == "ok":
                    return True, "ok"
                detail = "; ".join(str(r[0]) for r in rows[:5]) or "quick_check vacío"
                return False, detail
            except sqlite3.Error as exc:
                return False, str(exc)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                if self._conn.in_transaction:
                    self._conn.rollback()
            except sqlite3.Error:
                pass
            for pragma in ("PRAGMA wal_checkpoint(PASSIVE);", "PRAGMA optimize;"):
                try:
                    self._conn.execute(pragma)
                except sqlite3.Error:
                    pass
            self._conn.close()

    # ── Settings ─────────────────────────────────────────────────────────────
    def _set_setting_no_commit(self, key: str, value: Any) -> None:
        encoded = json.dumps(value, ensure_ascii=False)
        self._conn.execute(
            """
            INSERT INTO settings(key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, encoded),
        )

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
            if row is None:
                return default
            raw = row["value"]
            try:
                return json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                return raw

    def set_setting(self, key: str, value: Any) -> None:
        with self._transaction():
            self._set_setting_no_commit(key, value)

    # ── Todos ────────────────────────────────────────────────────────────────
    def list_todos(self, filter_mode: str = "all") -> list[dict[str, Any]]:
        query = "SELECT * FROM todos"
        if filter_mode == "pending":
            query += " WHERE completed = 0"
        elif filter_mode == "completed":
            query += " WHERE completed = 1"
        query += (
            " ORDER BY completed ASC, "
            "CASE priority WHEN 'alta' THEN 0 WHEN 'media' THEN 1 ELSE 2 END, "
            "id DESC"
        )
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(query).fetchall()
            return [dict(r) for r in rows]

    def add_todo(self, title: str, priority: str = "media") -> int:
        clean = title.strip()
        if not clean:
            return 0
        prio = priority if priority in ("alta", "media", "baja") else "media"
        with self._transaction():
            cur = self._conn.execute(
                "INSERT INTO todos(title, priority, completed, created_at) VALUES (?, ?, 0, ?)",
                (clean, prio, _now_iso()),
            )
            return int(cur.lastrowid)

    def toggle_todo(self, todo_id: int) -> bool:
        with self._transaction():
            row = self._conn.execute(
                "SELECT completed FROM todos WHERE id = ?", (todo_id,)
            ).fetchone()
            if row is None:
                return False
            new_val = 0 if row["completed"] else 1
            comp_at = _now_iso() if new_val else None
            self._conn.execute(
                "UPDATE todos SET completed = ?, completed_at = ? WHERE id = ?",
                (new_val, comp_at, todo_id),
            )
            return bool(new_val)

    def delete_todo(self, todo_id: int) -> None:
        with self._transaction():
            self._conn.execute("DELETE FROM todos WHERE id = ?", (todo_id,))

    def clear_completed_todos(self) -> int:
        with self._transaction():
            cur = self._conn.execute("DELETE FROM todos WHERE completed = 1")
            return cur.rowcount

    def get_todo(self, todo_id: int) -> dict[str, Any] | None:
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT * FROM todos WHERE id = ?", (todo_id,)
            ).fetchone()
            return dict(row) if row is not None else None

    def update_todo(self, todo_id: int, title: str, priority: str = "media") -> bool:
        clean = (title or "").strip()
        if not clean:
            return False
        prio = priority if priority in ("alta", "media", "baja") else "media"
        with self._transaction():
            cur = self._conn.execute(
                "UPDATE todos SET title = ?, priority = ? WHERE id = ?",
                (clean, prio, todo_id),
            )
            return cur.rowcount > 0

    def set_todo_completed(self, todo_id: int, completed: bool) -> bool:
        new_val = 1 if completed else 0
        comp_at = _now_iso() if new_val else None
        with self._transaction():
            cur = self._conn.execute(
                "UPDATE todos SET completed = ?, completed_at = ? WHERE id = ?",
                (new_val, comp_at, todo_id),
            )
            return cur.rowcount > 0

    def restore_todos(self, items: list[dict[str, Any]]) -> int:
        if not items:
            return 0
        restored = 0
        with self._transaction():
            for item in items:
                clean = str(item.get("title") or "").strip()
                if not clean:
                    continue
                prio_raw = str(item.get("priority") or "media")
                prio = prio_raw if prio_raw in ("alta", "media", "baja") else "media"
                completed = 1 if item.get("completed") else 0
                created_at = str(item.get("created_at") or _now_iso())
                completed_at = item.get("completed_at")
                if completed and not completed_at:
                    completed_at = _now_iso()
                elif not completed:
                    completed_at = None
                self._conn.execute(
                    "INSERT INTO todos(title, priority, completed, created_at, completed_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (clean, prio, completed, created_at, completed_at),
                )
                restored += 1
        return restored

    def todo_counts(self) -> tuple[int, int]:
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT COUNT(*) AS total, SUM(CASE WHEN completed=1 THEN 1 ELSE 0 END) AS done FROM todos"
            ).fetchone()
            total = int(row["total"] or 0)
            done = int(row["done"] or 0)
            return done, total

    # ── Calendar Events ──────────────────────────────────────────────────────
    def replace_events_for_source(self, source: str, events: list[dict[str, Any]]) -> None:
        with self._transaction():
            self._conn.execute("DELETE FROM calendar_events WHERE source = ?", (source,))
            for ev in events:
                self._conn.execute(
                    """
                    INSERT INTO calendar_events
                    (uid, title, start_iso, end_iso, location, description, source, all_day)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ev.get("uid", ""),
                        ev.get("title", "Sin título"),
                        ev["start_iso"],
                        ev["end_iso"],
                        ev.get("location", ""),
                        ev.get("description", ""),
                        source,
                        1 if ev.get("all_day") else 0,
                    ),
                )

    def add_local_event(
        self,
        title: str,
        start_iso: str,
        end_iso: str,
        location: str = "",
        description: str = "",
        all_day: bool = False,
        source: str = "local",
        uid: str = "",
    ) -> int:
        with self._transaction():
            cur = self._conn.execute(
                """
                INSERT INTO calendar_events
                (uid, title, start_iso, end_iso, location, description, source, all_day)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    title.strip(),
                    start_iso,
                    end_iso,
                    location.strip(),
                    description.strip(),
                    source,
                    1 if all_day else 0,
                ),
            )
            return int(cur.lastrowid)

    def delete_event(self, event_id: int) -> None:
        with self._transaction():
            self._conn.execute("DELETE FROM calendar_events WHERE id = ?", (event_id,))

    def list_events(self, start_iso: str | None = None, end_iso: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM calendar_events WHERE 1=1"
        params: list[Any] = []
        if start_iso:
            query += " AND end_iso >= ?"
            params.append(start_iso)
        if end_iso:
            query += " AND start_iso <= ?"
            params.append(end_iso)
        query += " ORDER BY start_iso ASC"
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    # ── Clipboard Items ──────────────────────────────────────────────────────
    def touch_clipboard_item_by_hash(self, item_type: str, content_hash: str) -> tuple[int, str] | None:
        """Actualiza timestamp si ya existe un ítem con ese hash (y archivo en disco para imágenes)."""
        with self._transaction():
            row = self._conn.execute(
                "SELECT id, image_path FROM clipboard_items WHERE content_hash = ? AND item_type = ?",
                (content_hash, item_type),
            ).fetchone()
            if row is None:
                return None
            img_path = str(row["image_path"] or "")
            if item_type == "image" and (not img_path or not Path(img_path).exists()):
                return None
            self._conn.execute(
                "UPDATE clipboard_items SET created_at = ? WHERE id = ?",
                (_now_iso(), int(row["id"])),
            )
            return int(row["id"]), img_path

    def upsert_clipboard_item(
        self,
        item_type: str,
        content_hash: str,
        content_text: str = "",
        image_path: str = "",
        width: int = 0,
        height: int = 0,
    ) -> int:
        now = _now_iso()
        to_unlink: list[str] = []
        with self._transaction():
            existing = self._conn.execute(
                "SELECT id, image_path FROM clipboard_items WHERE content_hash = ? AND item_type = ?",
                (content_hash, item_type),
            ).fetchone()
            if existing:
                old_id = int(existing["id"])
                old_img = existing["image_path"]
                if image_path and old_img and old_img != image_path:
                    to_unlink.append(image_path)
                self._conn.execute(
                    "UPDATE clipboard_items SET created_at = ? WHERE id = ?",
                    (now, old_id),
                )
                result_id = old_id
            else:
                cur = self._conn.execute(
                    """
                    INSERT INTO clipboard_items
                    (item_type, content_text, image_path, content_hash, width, height, pinned, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (item_type, content_text, image_path, content_hash, width, height, now),
                )
                to_unlink.extend(self._prune_clipboard(item_type))
                result_id = int(cur.lastrowid)
        # Borrar archivos solo después de confirmar el commit en SQLite.
        _safe_unlink_paths(to_unlink)
        return result_id

    def get_clipboard_limits(self) -> tuple[int, int]:
        max_t = self.get_setting("clipboard_max_texts", MAX_CLIPBOARD_TEXTS)
        max_i = self.get_setting("clipboard_max_images", MAX_CLIPBOARD_IMAGES)
        try:
            t_val = max(2, min(200, int(max_t)))
        except (TypeError, ValueError):
            t_val = MAX_CLIPBOARD_TEXTS
        try:
            i_val = max(1, min(100, int(max_i)))
        except (TypeError, ValueError):
            i_val = MAX_CLIPBOARD_IMAGES
        return t_val, i_val

    def set_clipboard_limits(self, max_texts: int, max_images: int) -> tuple[int, int]:
        t_val = max(2, min(200, int(max_texts)))
        i_val = max(1, min(100, int(max_images)))
        to_unlink: list[str] = []
        with self._transaction():
            self._set_setting_no_commit("clipboard_max_texts", t_val)
            self._set_setting_no_commit("clipboard_max_images", i_val)
            to_unlink.extend(self._prune_clipboard("text"))
            to_unlink.extend(self._prune_clipboard("image"))
        _safe_unlink_paths(to_unlink)
        return t_val, i_val

    def _prune_clipboard(self, item_type: str) -> list[str]:
        """Elimina filas excedentes dentro de la transacción activa y devuelve rutas a borrar post-commit."""
        max_t, max_i = self.get_clipboard_limits()
        limit = max_i if item_type == "image" else max_t
        rows = self._conn.execute(
            """
            SELECT id, image_path FROM clipboard_items
            WHERE item_type = ? AND pinned = 0
            ORDER BY created_at DESC, id DESC
            LIMIT -1 OFFSET ?
            """,
            (item_type, limit),
        ).fetchall()
        paths: list[str] = []
        for r in rows:
            if r["image_path"]:
                paths.append(str(r["image_path"]))
            self._conn.execute("DELETE FROM clipboard_items WHERE id = ?", (r["id"],))
        return paths

    def clipboard_counts(self) -> tuple[int, int]:
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(
                "SELECT item_type, COUNT(*) AS cnt FROM clipboard_items GROUP BY item_type"
            ).fetchall()
            counts = {r["item_type"]: int(r["cnt"] or 0) for r in rows}
            return counts.get("text", 0), counts.get("image", 0)

    def list_clipboard_image_paths(self) -> set[str]:
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(
                "SELECT image_path FROM clipboard_items WHERE item_type = 'image' AND image_path != ''"
            ).fetchall()
            return {str(r["image_path"]) for r in rows}

    def list_clipboard_items(self, filter_type: str = "all", search: str = "") -> list[dict[str, Any]]:
        query = "SELECT * FROM clipboard_items WHERE 1=1"
        params: list[Any] = []
        if filter_type in ("text", "image"):
            query += " AND item_type = ?"
            params.append(filter_type)
        elif filter_type == "pinned":
            query += " AND pinned = 1"
        term = search.strip()
        if term:
            query += " AND content_text LIKE ? ESCAPE '\\'"
            params.append(f"%{_escape_like(term)}%")
        query += " ORDER BY pinned DESC, created_at DESC, id DESC"
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def toggle_clipboard_pin(self, item_id: int) -> bool:
        with self._transaction():
            row = self._conn.execute(
                "SELECT pinned FROM clipboard_items WHERE id = ?", (item_id,)
            ).fetchone()
            if row is None:
                return False
            new_val = 0 if row["pinned"] else 1
            self._conn.execute(
                "UPDATE clipboard_items SET pinned = ? WHERE id = ?", (new_val, item_id)
            )
            return bool(new_val)

    def delete_clipboard_item(self, item_id: int) -> None:
        to_unlink: list[str] = []
        with self._transaction():
            row = self._conn.execute(
                "SELECT image_path FROM clipboard_items WHERE id = ?", (item_id,)
            ).fetchone()
            if row and row["image_path"]:
                to_unlink.append(str(row["image_path"]))
            self._conn.execute("DELETE FROM clipboard_items WHERE id = ?", (item_id,))
        _safe_unlink_paths(to_unlink)

    def clear_unpinned_clipboard(self) -> None:
        to_unlink: list[str] = []
        with self._transaction():
            rows = self._conn.execute(
                "SELECT id, image_path FROM clipboard_items WHERE pinned = 0"
            ).fetchall()
            for r in rows:
                if r["image_path"]:
                    to_unlink.append(str(r["image_path"]))
            self._conn.execute("DELETE FROM clipboard_items WHERE pinned = 0")
        _safe_unlink_paths(to_unlink)

    # ── Lyrics Cache ─────────────────────────────────────────────────────────
    def get_lyrics_cache(self, cache_key: str) -> dict[str, Any] | None:
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT * FROM lyrics_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            return dict(row) if row else None

    def set_lyrics_cache(
        self,
        cache_key: str,
        synced_lrc: str = "",
        plain_lyrics: str = "",
        offset_ms: int = 0,
    ) -> None:
        with self._transaction():
            self._conn.execute(
                """
                INSERT INTO lyrics_cache(cache_key, synced_lrc, plain_lyrics, offset_ms, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    synced_lrc = excluded.synced_lrc,
                    plain_lyrics = excluded.plain_lyrics,
                    offset_ms = excluded.offset_ms,
                    updated_at = excluded.updated_at
                """,
                (cache_key, synced_lrc, plain_lyrics, offset_ms, _now_iso()),
            )

    def update_lyrics_offset(self, cache_key: str, offset_ms: int) -> None:
        with self._transaction():
            self._conn.execute(
                "UPDATE lyrics_cache SET offset_ms = ?, updated_at = ? WHERE cache_key = ?",
                (offset_ms, _now_iso(), cache_key),
            )

    # ── Weather Cache ────────────────────────────────────────────────────────
    def get_weather_cache(self, cache_key: str) -> dict[str, Any] | None:
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT payload_json, updated_at FROM weather_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if not row:
                return None
            try:
                data = json.loads(row["payload_json"])
            except (json.JSONDecodeError, TypeError):
                return None
            if not isinstance(data, dict):
                return None
            data["_cached_at"] = row["updated_at"]
            return data

    def set_weather_cache(self, cache_key: str, payload: dict[str, Any]) -> None:
        with self._transaction():
            self._conn.execute(
                """
                INSERT INTO weather_cache(cache_key, payload_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (cache_key, json.dumps(payload, ensure_ascii=False), _now_iso()),
            )

    # ── Gemini Persistent Chat ───────────────────────────────────────────────
    def add_gemini_message(self, role: str, text: str, model: str = "", max_messages: int = 80) -> int:
        clean_role = "model" if role == "model" else "user"
        with self._transaction():
            cur = self._conn.execute(
                """
                INSERT INTO gemini_messages (role, text, model, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (clean_role, text, model, _now_iso()),
            )
            self._conn.execute(
                """
                DELETE FROM gemini_messages
                WHERE id NOT IN (
                    SELECT id FROM gemini_messages ORDER BY id DESC LIMIT ?
                )
                """,
                (max(10, int(max_messages)),),
            )
            return int(cur.lastrowid)

    def add_gemini_turn(self, user_text: str, model_text: str, model: str = "", max_messages: int = 80) -> None:
        """Persiste atómicamente el par (user, model) en una sola transacción conservando orden."""
        now = _now_iso()
        with self._transaction():
            self._conn.execute(
                "INSERT INTO gemini_messages (role, text, model, created_at) VALUES (?, ?, ?, ?)",
                ("user", user_text, "", now),
            )
            self._conn.execute(
                "INSERT INTO gemini_messages (role, text, model, created_at) VALUES (?, ?, ?, ?)",
                ("model", model_text, model, now),
            )
            self._conn.execute(
                """
                DELETE FROM gemini_messages
                WHERE id NOT IN (
                    SELECT id FROM gemini_messages ORDER BY id DESC LIMIT ?
                )
                """,
                (max(10, int(max_messages)),),
            )

    def list_gemini_messages(self, limit: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(
                """
                SELECT * FROM (
                    SELECT id, role, text, model, created_at
                    FROM gemini_messages
                    ORDER BY id DESC
                    LIMIT ?
                ) ORDER BY id ASC
                """,
                (max(1, int(limit)),),
            ).fetchall()
            return [dict(r) for r in rows]

    def clear_gemini_messages(self) -> None:
        with self._transaction():
            self._conn.execute("DELETE FROM gemini_messages")
