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
    source_id TEXT,
    last_seen_at TEXT,
    UNIQUE(task_id, source_path, source_size, source_mtime_ns)
);

CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    stable_key TEXT NOT NULL UNIQUE,
    display_name TEXT,
    manufacturer TEXT,
    model TEXT,
    serial TEXT,
    volume_uuid TEXT,
    volume_name TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    connected INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_devices_stable_key ON devices(stable_key);

CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    device_id TEXT REFERENCES devices(id),
    adapter_type TEXT NOT NULL DEFAULT 'filesystem',
    display_name TEXT,
    root_path TEXT NOT NULL,
    volume_uuid TEXT,
    volume_name TEXT,
    relative_root TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    connected INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    UNIQUE(root_path)
);

CREATE INDEX IF NOT EXISTS idx_sources_device ON sources(device_id);
CREATE INDEX IF NOT EXISTS idx_sources_enabled ON sources(enabled, connected);

CREATE TABLE IF NOT EXISTS recording_titles (
    task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    title TEXT,
    source TEXT NOT NULL DEFAULT 'fallback',
    status TEXT NOT NULL DEFAULT 'pending',
    provider TEXT,
    model TEXT,
    prompt_version TEXT,
    transcript_hash TEXT,
    confidence REAL,
    last_error TEXT,
    generated_at TEXT,
    edited_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_recording_titles_status ON recording_titles(status, updated_at);

CREATE TABLE IF NOT EXISTS ingest_batch_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    task_id TEXT REFERENCES tasks(id),
    source_path TEXT NOT NULL,
    status TEXT NOT NULL,
    content_hash TEXT,
    verified_at TEXT,
    last_error TEXT,
    UNIQUE(batch_id, source_path)
);

CREATE INDEX IF NOT EXISTS idx_ingest_batch_items_batch ON ingest_batch_items(batch_id, status);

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
    source_id TEXT,
    started_at TEXT NOT NULL,
    scan_finished_at TEXT,
    verified_at TEXT,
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
            # The schema above creates these columns for new databases.  Keep
            # migrations explicit and repeatable for databases from M1-M3.
            self._ensure_columns(connection, "task_sources", {
                "source_id": "TEXT",
                "last_seen_at": "TEXT",
            })
            self._ensure_columns(connection, "batches", {
                "source_id": "TEXT",
                "scan_finished_at": "TEXT",
                "verified_at": "TEXT",
            })
            # Older builds persisted localized fallbacks and generic Windows
            # disk labels as device names. Clear them so the UI can render its
            # own fallback instead of showing "Microsoft 虚拟磁盘" after an
            # upgrade.
            connection.execute(
                """UPDATE devices SET model=NULL
                   WHERE model='未知设备'
                      OR LOWER(TRIM(model)) LIKE '%virtual disk%'
                      OR model LIKE '%虚拟磁盘%'"""
            )
            connection.execute(
                """UPDATE devices SET display_name=NULL
                   WHERE LOWER(TRIM(display_name)) LIKE '%virtual disk%'
                      OR display_name LIKE '%虚拟磁盘%'"""
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_task_sources_source ON task_sources(source_id, last_seen_at)")
        from .references import ensure_library_identity
        ensure_library_identity(self)

    @staticmethod
    def _ensure_columns(connection: sqlite3.Connection, table: str, definitions: dict[str, str]) -> None:
        columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        for name, definition in definitions.items():
            if name not in columns:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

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
                """SELECT t.* FROM tasks t
                   WHERE (t.source_path=? AND t.source_size=? AND t.source_mtime_ns=?)
                      OR EXISTS (
                          SELECT 1 FROM task_sources ts
                          WHERE ts.task_id=t.id AND ts.source_path=?
                            AND ts.source_size=? AND ts.source_mtime_ns=?
                      )
                   ORDER BY updated_at DESC LIMIT 1""",
                (source_path, size, mtime_ns, source_path, size, mtime_ns),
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

    def add_source(
        self,
        task_id: str,
        metadata: dict[str, Any],
        imported_at: str,
        *,
        source_id: str | None = None,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO task_sources
                   (task_id, source_path, source_device_id, original_filename, source_size,
                    source_mtime_ns, source_mtime, imported_at, source_id, last_seen_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task_id,
                    metadata["source_path"],
                    metadata.get("source_device_id"),
                    Path(metadata["source_path"]).name,
                    metadata["source_size"],
                    metadata["source_mtime_ns"],
                    metadata["source_mtime"],
                    imported_at,
                    source_id or metadata.get("source_id"),
                    imported_at,
                ),
            )
            connection.execute(
                """UPDATE task_sources SET last_seen_at=?, source_id=COALESCE(source_id, ?)
                   WHERE task_id=? AND source_path=? AND source_size=? AND source_mtime_ns=?""",
                (imported_at, source_id or metadata.get("source_id"), task_id,
                 metadata["source_path"], metadata["source_size"], metadata["source_mtime_ns"]),
            )

    def touch_source(self, task_id: str, metadata: dict[str, Any], seen_at: str) -> None:
        """Update provenance presence without opening the source file."""
        with self.connection() as connection:
            connection.execute(
                """UPDATE task_sources SET last_seen_at=?, source_id=COALESCE(source_id, ?)
                   WHERE task_id=? AND source_path=? AND source_size=? AND source_mtime_ns=?""",
                (seen_at, metadata.get("source_id"), task_id, metadata["source_path"],
                 metadata["source_size"], metadata["source_mtime_ns"]),
            )

    def upsert_device(self, values: dict[str, Any]) -> str:
        """Register a physical/removable device without tying library data to it."""
        now = values.get("updated_at") or datetime.now().astimezone().isoformat(timespec="seconds")
        device_id = str(values.get("id") or values["stable_key"])
        with self.connection() as connection:
            connection.execute(
                """INSERT INTO devices
                   (id, stable_key, display_name, manufacturer, model, serial, volume_uuid,
                    volume_name, first_seen_at, last_seen_at, connected, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(stable_key) DO UPDATE SET
                     display_name=COALESCE(excluded.display_name, devices.display_name),
                     manufacturer=COALESCE(excluded.manufacturer, devices.manufacturer),
                     model=COALESCE(excluded.model, devices.model),
                     serial=COALESCE(excluded.serial, devices.serial),
                     volume_uuid=COALESCE(excluded.volume_uuid, devices.volume_uuid),
                     volume_name=COALESCE(excluded.volume_name, devices.volume_name),
                     last_seen_at=excluded.last_seen_at, connected=excluded.connected,
                     updated_at=excluded.updated_at""",
                (device_id, values["stable_key"], values.get("display_name"), values.get("manufacturer"),
                 values.get("model"), values.get("serial"), values.get("volume_uuid"), values.get("volume_name"),
                 values.get("first_seen_at", now), values.get("last_seen_at", now),
                 1 if values.get("connected", True) else 0, now),
            )
            row = connection.execute("SELECT id FROM devices WHERE stable_key=?", (values["stable_key"],)).fetchone()
        return str(row[0])

    def upsert_source(self, values: dict[str, Any]) -> str:
        now = values.get("updated_at") or datetime.now().astimezone().isoformat(timespec="seconds")
        source_id = str(values.get("id") or __import__("uuid").uuid4().hex)
        root_path = str(values["root_path"])
        with self.connection() as connection:
            connection.execute(
                """INSERT INTO sources
                   (id, device_id, adapter_type, display_name, root_path, volume_uuid, volume_name,
                    relative_root, enabled, first_seen_at, last_seen_at, connected, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(root_path) DO UPDATE SET
                     device_id=COALESCE(excluded.device_id, sources.device_id),
                     display_name=COALESCE(excluded.display_name, sources.display_name),
                     volume_uuid=COALESCE(excluded.volume_uuid, sources.volume_uuid),
                     volume_name=COALESCE(excluded.volume_name, sources.volume_name),
                     relative_root=COALESCE(excluded.relative_root, sources.relative_root),
                     enabled=excluded.enabled, last_seen_at=excluded.last_seen_at,
                     connected=excluded.connected, updated_at=excluded.updated_at""",
                (source_id, values.get("device_id"), values.get("adapter_type", "filesystem"),
                 values.get("display_name"), root_path, values.get("volume_uuid"), values.get("volume_name"),
                 values.get("relative_root"), 1 if values.get("enabled", True) else 0,
                 values.get("first_seen_at", now), values.get("last_seen_at", now),
                 1 if values.get("connected", True) else 0, now),
            )
            row = connection.execute("SELECT id FROM sources WHERE root_path=?", (root_path,)).fetchone()
        return str(row[0])

    def source_by_root(self, root_path: str) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute("SELECT * FROM sources WHERE root_path=?", (root_path,)).fetchone()

    def source_by_id(self, source_id: str) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()

    def list_sources(self, *, enabled_only: bool = False) -> list[sqlite3.Row]:
        query = "SELECT * FROM sources"
        if enabled_only:
            query += " WHERE enabled=1"
        query += " ORDER BY display_name COLLATE NOCASE, root_path"
        with self.connection() as connection:
            return list(connection.execute(query))

    def list_devices(self) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(connection.execute("SELECT * FROM devices ORDER BY COALESCE(display_name, model, stable_key) COLLATE NOCASE"))

    def update_device(self, device_id: str, *, display_name: str | None = None,
                      enabled: bool | None = None) -> None:
        values: dict[str, Any] = {}
        if display_name is not None:
            values["display_name"] = display_name.strip() or None
        if enabled is not None:
            # Device enablement is represented by its sources; keep the
            # device label update narrow and avoid deleting provenance.
            with self.connection() as connection:
                connection.execute("UPDATE sources SET enabled=? WHERE device_id=?", (1 if enabled else 0, device_id))
        if values:
            values["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            assignments = ", ".join(f"{key}=?" for key in values)
            with self.connection() as connection:
                connection.execute(f"UPDATE devices SET {assignments} WHERE id=?", (*values.values(), device_id))

    def update_source(self, source_id: str, *, display_name: str | None = None,
                      enabled: bool | None = None) -> None:
        values: dict[str, Any] = {}
        if display_name is not None:
            values["display_name"] = display_name.strip() or None
        if enabled is not None:
            values["enabled"] = 1 if enabled else 0
        if values:
            values["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            assignments = ", ".join(f"{key}=?" for key in values)
            with self.connection() as connection:
                connection.execute(f"UPDATE sources SET {assignments} WHERE id=?", (*values.values(), source_id))

    def mark_source_presence(self, source_id: str, *, connected: bool, when: str | None = None) -> None:
        stamp = when or datetime.now().astimezone().isoformat(timespec="seconds")
        with self.connection() as connection:
            connection.execute("UPDATE sources SET connected=?, last_seen_at=?, updated_at=? WHERE id=?",
                               (1 if connected else 0, stamp, stamp, source_id))
            row = connection.execute("SELECT device_id FROM sources WHERE id=?", (source_id,)).fetchone()
            if row and row[0]:
                connection.execute("UPDATE devices SET connected=?, last_seen_at=?, updated_at=? WHERE id=?",
                                   (1 if connected else 0, stamp, stamp, row[0]))

    def create_batch(self, batch_id: str, started_at: str, *, source_id: str | None = None) -> None:
        with self.connection() as connection:
            connection.execute("INSERT INTO batches(id, source_id, started_at) VALUES (?, ?, ?)",
                               (batch_id, source_id, started_at))

    def add_batch_item(self, batch_id: str, *, task_id: str | None, source_path: str,
                       status: str, content_hash: str | None = None,
                       verified_at: str | None = None, last_error: str | None = None) -> None:
        with self.connection() as connection:
            connection.execute(
                """INSERT INTO ingest_batch_items(batch_id, task_id, source_path, status, content_hash, verified_at, last_error)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(batch_id, source_path) DO UPDATE SET task_id=excluded.task_id,
                     status=excluded.status, content_hash=excluded.content_hash,
                     verified_at=excluded.verified_at, last_error=excluded.last_error""",
                (batch_id, task_id, source_path, status, content_hash, verified_at, last_error),
            )

    def batch_items(self, batch_id: str) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(connection.execute("SELECT * FROM ingest_batch_items WHERE batch_id=? ORDER BY id", (batch_id,)))

    def batch_security(self, batch_id: str) -> dict[str, Any]:
        """Compute read-only import assurances for one bounded scan batch."""
        batch = self.latest_batch() if batch_id == "latest" else None
        with self.connection() as connection:
            if batch is None:
                batch = connection.execute("SELECT * FROM batches WHERE id=?", (batch_id,)).fetchone()
            items = list(connection.execute("SELECT status FROM ingest_batch_items WHERE batch_id=?", (batch["id"],))) if batch else []
        statuses = [str(item["status"]) for item in items]
        secured_statuses = {"verified", "duplicate_with_verified_object"}
        active_statuses = {"discovered", "waiting", "copying", "importing"}
        all_secured = bool(batch) and bool(batch["source_available"]) and int(batch["files_seen"] or 0) == len(items) and all(status in secured_statuses for status in statuses)
        return {
            "batch_id": batch["id"] if batch else batch_id,
            "source_id": batch["source_id"] if batch else None,
            "safe_to_disconnect": not any(status in active_statuses for status in statuses),
            "all_supported_recordings_secured": all_secured,
            "files_seen": int(batch["files_seen"] or 0) if batch else 0,
            "waiting": statuses.count("waiting"),
            "copying": statuses.count("copying") + statuses.count("importing"),
            "failed": statuses.count("failed"),
            "reason": "all_verified" if all_secured else ("import_in_progress" if any(status in active_statuses for status in statuses) else "needs_attention"),
        }

    def upsert_title(self, task_id: str, values: dict[str, Any]) -> None:
        allowed = {"title", "source", "status", "provider", "model", "prompt_version",
                   "transcript_hash", "confidence", "last_error", "generated_at", "edited_at", "updated_at"}
        values = {key: value for key, value in values.items() if key in allowed}
        values.setdefault("updated_at", datetime.now().astimezone().isoformat(timespec="seconds"))
        columns = ", ".join(["task_id", *values])
        placeholders = ", ".join("?" for _ in columns.split(", "))
        with self.connection() as connection:
            connection.execute(
                f"INSERT INTO recording_titles({columns}) VALUES ({placeholders}) ON CONFLICT(task_id) DO UPDATE SET "
                + ", ".join(f"{key}=excluded.{key}" for key in values),
                (task_id, *values.values()),
            )

    def title_for_task(self, task_id: str) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute("SELECT * FROM recording_titles WHERE task_id=?", (task_id,)).fetchone()

    def list_recordings(self, *, query: str | None = None, status: str | None = None,
                        limit: int = 100, offset: int = 0) -> list[sqlite3.Row]:
        clauses, params = [], []
        if query:
            needle = f"%{query}%"
            clauses.append("(COALESCE(rt.title, '') LIKE ? OR t.original_filename LIKE ? OR t.source_path LIKE ? OR COALESCE(t.transcript_path, '') LIKE ?)")
            params.extend([needle] * 4)
        if status:
            if status in {"processing", "in_progress"}:
                clauses.append("t.stage IN ('importing','imported','exporting','transcribing')")
            elif status in {"needs_processing", "needs_attention"}:
                clauses.append("(t.status='failed' OR COALESCE(rt.status, '') IN ('failed','pending'))")
            else:
                clauses.append("t.stage=?")
                params.append(status)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.extend([max(1, min(int(limit), 500)), max(0, int(offset))])
        with self.connection() as connection:
            return list(connection.execute(
                """SELECT t.*, rt.title AS topic_title, rt.source AS title_source, rt.status AS title_status,
                          rt.confidence AS title_confidence, rt.last_error AS title_error
                   FROM tasks t LEFT JOIN recording_titles rt ON rt.task_id=t.id""" + where
                + " ORDER BY COALESCE(t.source_mtime, t.created_at) DESC, t.created_at DESC LIMIT ? OFFSET ?", params))

    def recording_count(self, *, query: str | None = None, status: str | None = None) -> int:
        clauses, params = [], []
        if query:
            needle = f"%{query}%"; clauses.append("(COALESCE(rt.title, '') LIKE ? OR t.original_filename LIKE ? OR t.source_path LIKE ? OR COALESCE(t.transcript_path, '') LIKE ?)"); params.extend([needle] * 4)
        if status:
            if status in {"processing", "in_progress"}:
                clauses.append("t.stage IN ('importing','imported','exporting','transcribing')")
            elif status in {"needs_processing", "needs_attention"}:
                clauses.append("(t.status='failed' OR COALESCE(rt.status, '') IN ('failed','pending'))")
            else:
                clauses.append("t.stage=?"); params.append(status)
        with self.connection() as connection:
            return int(connection.execute("SELECT COUNT(*) FROM tasks t LEFT JOIN recording_titles rt ON rt.task_id=t.id" + ((" WHERE " + " AND ".join(clauses)) if clauses else ""), params).fetchone()[0])

    def recording_sources(self, task_id: str) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(connection.execute(
                """SELECT ts.*, s.display_name AS source_name, s.device_id,
                          COALESCE(d.display_name, d.model) AS device_name,
                          d.model AS device_model FROM task_sources ts
                   LEFT JOIN sources s ON s.id=ts.source_id LEFT JOIN devices d ON d.id=COALESCE(s.device_id, ts.source_device_id)
                WHERE ts.task_id=? ORDER BY ts.imported_at""", (task_id,)))

    def recording_by_id(self, task_id: str) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute(
                """SELECT t.*, rt.title AS topic_title, rt.source AS title_source,
                          rt.status AS title_status, rt.confidence AS title_confidence, rt.last_error AS title_error
                   FROM tasks t LEFT JOIN recording_titles rt ON rt.task_id=t.id
                   WHERE t.id=?""", (task_id,)).fetchone()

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

    def prepare_retranscription(self, task_id: str, result_path: str, now: float) -> sqlite3.Row:
        """Invalidate a completed result while keeping its old JSON path."""
        with self.connection() as connection:
            task = connection.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if task is None:
                raise KeyError(f"找不到任务 {task_id}")
            connection.execute(
                """UPDATE tasks SET stage='imported', status='waiting', failed_stage=NULL,
                   last_error=NULL, next_retry_at=?, retry_count=retry_count+1,
                   result_path=?, result_hash=NULL, started_at=NULL, completed_at=NULL,
                   duration_seconds=NULL, updated_at=? WHERE id=?""",
                (now, result_path, datetime.now().astimezone().isoformat(timespec="seconds"), task_id),
            )
            return connection.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
