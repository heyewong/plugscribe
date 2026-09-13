from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL UNIQUE,
    original_filename TEXT NOT NULL,
    source_path TEXT NOT NULL,
    source_device_id TEXT,
    source_size INTEGER NOT NULL,
    source_mtime_ns INTEGER NOT NULL,
    source_mtime TEXT NOT NULL,
    discovered_at TEXT NOT NULL,
    imported_at TEXT,
    imported_path TEXT,
    output_dir TEXT,
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    failed_stage TEXT,
    last_error TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    next_retry_at REAL,
    result_path TEXT,
    result_hash TEXT,
    transcript_path TEXT,
    transcript_hash TEXT,
    markdown_path TEXT,
    markdown_hash TEXT,
    txt_path TEXT,
    txt_hash TEXT,
    srt_path TEXT,
    srt_hash TEXT,
    started_at TEXT,
    completed_at TEXT,
    duration_seconds REAL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_tasks_source_path ON tasks(source_path);

CREATE TABLE IF NOT EXISTS task_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    source_path TEXT NOT NULL,
    source_device_id TEXT,
    original_filename TEXT NOT NULL,
    source_size INTEGER NOT NULL,
    source_mtime_ns INTEGER NOT NULL,
    source_mtime TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    UNIQUE(task_id, source_path, source_size, source_mtime_ns)
);

CREATE TABLE IF NOT EXISTS source_observations (
    source_path TEXT PRIMARY KEY,
    source_size INTEGER NOT NULL,
    source_mtime_ns INTEGER NOT NULL,
    first_seen_at REAL NOT NULL,
    stable_since REAL NOT NULL,
    last_seen_at REAL NOT NULL,
    last_error TEXT,
    error_count INTEGER NOT NULL DEFAULT 0,
    next_retry_at REAL
);

CREATE TABLE IF NOT EXISTS app_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_import_at TEXT,
    source_available INTEGER NOT NULL DEFAULT 0,
    files_seen INTEGER NOT NULL DEFAULT 0,
    new_recordings INTEGER NOT NULL DEFAULT 0,
    duplicates INTEGER NOT NULL DEFAULT 0,
    waiting_stable INTEGER NOT NULL DEFAULT 0,
    import_failed INTEGER NOT NULL DEFAULT 0,
    import_notification_sent_at TEXT
);

CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY,
    event_key TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL,
    task_id TEXT,
    batch_id TEXT,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    action_url TEXT,
    created_at TEXT NOT NULL,
    sent_at TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);

CREATE INDEX IF NOT EXISTS idx_notifications_pending ON notifications(sent_at, created_at);

CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY,
    action_type TEXT NOT NULL,
    task_id TEXT,
    status TEXT NOT NULL,
    message TEXT NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);
"""


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def _initialize(self) -> None:
        with self.connection() as connection:
            connection.executescript(SCHEMA)
            columns = {row[1] for row in connection.execute("PRAGMA table_info(tasks)")}
            for name, definition in (
                ("started_at", "TEXT"),
                ("completed_at", "TEXT"),
                ("duration_seconds", "REAL"),
                ("txt_path", "TEXT"),
                ("txt_hash", "TEXT"),
                ("srt_path", "TEXT"),
                ("srt_hash", "TEXT"),
            ):
                if name not in columns:
                    connection.execute(f"ALTER TABLE tasks ADD COLUMN {name} {definition}")

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def observe(self, source_path: str, size: int, mtime_ns: int, now: float) -> sqlite3.Row:
        with self.connection() as connection:
            current = connection.execute(
                "SELECT * FROM source_observations WHERE source_path = ?", (source_path,)
            ).fetchone()
            if current is None or current["source_size"] != size or current["source_mtime_ns"] != mtime_ns:
                connection.execute(
                    """INSERT INTO source_observations
                       (source_path, source_size, source_mtime_ns, first_seen_at, stable_since, last_seen_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(source_path) DO UPDATE SET
                         source_size=excluded.source_size,
                         source_mtime_ns=excluded.source_mtime_ns,
                         first_seen_at=excluded.first_seen_at,
                         stable_since=excluded.stable_since,
                         last_seen_at=excluded.last_seen_at,
                         last_error=NULL,
                         error_count=0,
                         next_retry_at=NULL""",
                    (source_path, size, mtime_ns, now, now, now),
                )
            else:
                connection.execute(
                    "UPDATE source_observations SET last_seen_at = ? WHERE source_path = ?",
                    (now, source_path),
                )
            return connection.execute(
                "SELECT * FROM source_observations WHERE source_path = ?", (source_path,)
            ).fetchone()

    def observation_error(self, source_path: str, error: str, next_retry_at: float) -> None:
        with self.connection() as connection:
            connection.execute(
                """UPDATE source_observations
                   SET last_error = ?, error_count = error_count + 1, next_retry_at = ?
                   WHERE source_path = ?""",
                (error, next_retry_at, source_path),
            )

    def clear_observation_error(self, source_path: str) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE source_observations SET last_error=NULL, error_count=0, next_retry_at=NULL WHERE source_path=?",
                (source_path,),
            )

    def prune_observations(self, seen_paths: set[str]) -> None:
        with self.connection() as connection:
            if not seen_paths:
                connection.execute("DELETE FROM source_observations")
                return
            placeholders = ", ".join("?" for _ in seen_paths)
            connection.execute(
                f"DELETE FROM source_observations WHERE source_path NOT IN ({placeholders})",
                tuple(seen_paths),
            )

    def task_by_hash(self, content_hash: str) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute("SELECT * FROM tasks WHERE content_hash = ?", (content_hash,)).fetchone()

    def task_by_id(self, task_id: str) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()

    def task_for_source(self, source_path: str, size: int, mtime_ns: int) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute(
                """SELECT * FROM tasks WHERE source_path=? AND source_size=? AND source_mtime_ns=?
                   ORDER BY updated_at DESC LIMIT 1""",
                (source_path, size, mtime_ns),
            ).fetchone()

    def observation_for(self, source_path: str) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute(
                "SELECT * FROM source_observations WHERE source_path = ?", (source_path,)
            ).fetchone()

    def create_task(self, values: dict[str, Any]) -> str:
        with self.connection() as connection:
            columns = ", ".join(values)
            placeholders = ", ".join("?" for _ in values)
            connection.execute(
                f"INSERT INTO tasks ({columns}) VALUES ({placeholders})", tuple(values.values())
            )
        return str(values["id"])

    def add_source(self, task_id: str, metadata: dict[str, Any], imported_at: str) -> None:
        with self.connection() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO task_sources
                   (task_id, source_path, source_device_id, original_filename, source_size,
                    source_mtime_ns, source_mtime, imported_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task_id,
                    metadata["source_path"],
                    metadata.get("source_device_id"),
                    Path(metadata["source_path"]).name,
                    metadata["source_size"],
                    metadata["source_mtime_ns"],
                    metadata["source_mtime"],
                    imported_at,
                ),
            )

    def update_task(self, task_id: str, **values: Any) -> None:
        if not values:
            return
        updated_at = values.pop("updated_at", None) or datetime.now().astimezone().isoformat(timespec="seconds")
        if not values:
            with self.connection() as connection:
                connection.execute("UPDATE tasks SET updated_at = ? WHERE id = ?", (updated_at, task_id))
            return
        assignments = ", ".join(f"{key} = ?" for key in values)
        with self.connection() as connection:
            connection.execute(
                f"UPDATE tasks SET {assignments}, updated_at = ? WHERE id = ?",
                (*values.values(), updated_at, task_id),
            )

    def set_state(self, key: str, value: Any) -> None:
        import json

        serialized = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        updated_at = datetime.now().astimezone().isoformat(timespec="seconds")
        with self.connection() as connection:
            connection.execute(
                """INSERT INTO app_state(key, value, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                (key, serialized, updated_at),
            )

    def get_state(self, key: str, default: Any = None) -> Any:
        import json

        with self.connection() as connection:
            row = connection.execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row[0])
        except (TypeError, json.JSONDecodeError):
            return row[0]

    def create_batch(self, batch_id: str, started_at: str) -> None:
        with self.connection() as connection:
            connection.execute("INSERT INTO batches(id, started_at) VALUES (?, ?)", (batch_id, started_at))

    def finish_batch(self, batch_id: str, **values: Any) -> None:
        if not values:
            return
        assignments = ", ".join(f"{key} = ?" for key in values)
        with self.connection() as connection:
            connection.execute(f"UPDATE batches SET {assignments} WHERE id=?", (*values.values(), batch_id))

    def latest_batch(self) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute("SELECT * FROM batches ORDER BY started_at DESC LIMIT 1").fetchone()

    def create_notification(self, values: dict[str, Any]) -> bool:
        columns = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        with self.connection() as connection:
            cursor = connection.execute(
                f"INSERT OR IGNORE INTO notifications ({columns}) VALUES ({placeholders})",
                tuple(values.values()),
            )
            return cursor.rowcount == 1

    def pending_notifications(self, limit: int = 20) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(connection.execute(
                "SELECT * FROM notifications WHERE sent_at IS NULL ORDER BY created_at LIMIT ?", (limit,)
            ))

    def notification_for_event(self, event_key: str) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute("SELECT * FROM notifications WHERE event_key=?", (event_key,)).fetchone()

    def mark_notification_sent(self, notification_id: str) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE notifications SET sent_at=?, attempt_count=attempt_count+1, last_error=NULL WHERE id=?",
                (datetime.now().astimezone().isoformat(timespec="seconds"), notification_id),
            )

    def mark_notification_failed(self, notification_id: str, error: str) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE notifications SET attempt_count=attempt_count+1, last_error=? WHERE id=?",
                (error[:800], notification_id),
            )

    def create_action(self, values: dict[str, Any]) -> None:
        columns = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        with self.connection() as connection:
            connection.execute(
                f"INSERT INTO actions ({columns}) VALUES ({placeholders})", tuple(values.values())
            )

    def update_action(self, action_id: str, **values: Any) -> None:
        if not values:
            return
        assignments = ", ".join(f"{key}=?" for key in values)
        with self.connection() as connection:
            connection.execute(f"UPDATE actions SET {assignments} WHERE id=?", (*values.values(), action_id))

    def action_by_id(self, action_id: str) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()

    def list_tasks(self, limit: int = 100) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(connection.execute("SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)))

    def list_failed(self) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(connection.execute("SELECT * FROM tasks WHERE status='failed' ORDER BY updated_at"))

    def retry_task(self, task_id: str, now: float) -> sqlite3.Row:
        with self.connection() as connection:
            task = connection.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if task is None:
                raise KeyError(f"找不到任务 {task_id}")
            stage = task["failed_stage"] or "discovered"
            connection.execute(
                """UPDATE tasks SET stage=?, status='waiting', failed_stage=NULL, last_error=NULL,
                   next_retry_at=?, retry_count=retry_count+1, started_at=NULL, completed_at=NULL,
                   duration_seconds=NULL, updated_at=? WHERE id=?""",
                (stage, now, datetime.now().astimezone().isoformat(timespec="seconds"), task_id),
            )
            return connection.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
