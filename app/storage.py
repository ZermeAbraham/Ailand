"""Gestor de persistencia SQLite thread-safe para Ailand."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import DB_PATH, MAX_CLIPBOARD_IMAGES, MAX_CLIPBOARD_TEXTS, ensure_directories

_SCHEMA_USER_VERSION = 1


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


class StorageManager:
    """Almacenamiento SQLite en modo WAL protegido con RLock para uso seguro entre hilos."""

    def __init__(self, db_path: Path | None = None) -> None:
        ensure_directories()
        self.db_path = Path(db_path) if db_path else DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute("PRAGMA temp_store=MEMORY;")
            self._create_tables()
            row = self._conn.execute("PRAGMA user_version;").fetchone()
            cur_ver = int(row[0] or 0) if row is not None else 0
            if cur_ver == 0:
                self._conn.execute(f"PRAGMA user_version = {_SCHEMA_USER_VERSION};")
                self._conn.commit()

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
