from __future__ import annotations

import json
import time
import uuid
import hashlib
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Any, Callable

from .config import Config
from .db import Database
from .device import device_info, volume_root_for
from .event_hook import EVENT_TRANSCRIPTION_COMPLETED, EventHookDispatcher
from .export import Exporter
from .transcription import build_transcriber
from .credentials import CredentialStore
from .util import (
    atomic_copy_verified,
    atomic_write_json,
    file_hash,
    iter_files,
    metadata_signature,
    now_iso,
    short_error,
    source_metadata,
)
from . import platform_support
from .volume_identity import volume_identity, volume_is_removable
from .windows_volumes import removable_drive_roots


class Pipeline:
    def __init__(
        self,
        config: Config,
        *,
        transcriber: Any | None = None,
        credential_store: CredentialStore | None = None,
        exporter: Exporter | None = None,
        copy_func: Callable[[Path, Path, str | None], str] | None = None,
        title_service: Any | None = None,
        clock: Callable[[], float] = time.time,
        interruption_event: Event | None = None,
    ):
        self.config = config
        self.config.app_data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(self.config.app_data_dir / "plugscribe.sqlite3")
        self.api_base_url = "http://127.0.0.1:8765"
        self.event_hook = EventHookDispatcher(
            config.event_hook, api_base_url=lambda: self.api_base_url
        )
        self.transcriber = transcriber or build_transcriber(config, credential_store=credential_store)
        self.exporter = exporter or Exporter(
            config.output_dir,
            formats=config.output_formats,
            include_timestamps=config.include_timestamps,
            include_speakers=config.include_speakers,
            language=config.ui_language,
            library_id=self.db.get_state("library_id"),
        )
        self.copy_func = copy_func or atomic_copy_verified
        self.title_service = title_service
        self.clock = clock
        self.interruption_event = interruption_event

    def scan_roots(self) -> tuple[Path, ...]:
        """Return only explicitly configured roots.

        Removable volumes discovered on Windows are candidates for the user to
        authorize, never scan roots on their own.  Plugging in an unrelated
        disk must not create import or transcription work.
        """
        roots = list(self.config.source_dirs)
        result: list[Path] = []
        seen: set[str] = set()
        for root in roots:
            path = Path(root)
            key = str(path).casefold()
            if key not in seen:
                seen.add(key)
                result.append(path)
        return tuple(result)

    def volume_status(self, root: Path) -> dict[str, Any]:
        """Describe whether *root* may be scanned without another confirmation."""
        path = Path(root)
        removable = volume_is_removable(path)
        identity = volume_identity(path)
        authorized = self.config.authorized_volumes
        if not removable:
            needs_confirmation = False
        elif authorized is None:
            # Legacy config: the configured source itself is the authorization.
            needs_confirmation = False
        elif identity is None:
            # Identity extraction failed; never block an explicitly configured
            # source forever, but keep the guard for volumes we can identify.
            needs_confirmation = False
        else:
            needs_confirmation = identity not in authorized
        return {
            "root": str(path),
            "identity": identity,
            "removable": removable,
            "authorized": not needs_confirmation,
            "needs_confirmation": needs_confirmation,
        }

    def discover_volume_candidates(self) -> tuple[dict[str, Any], ...]:
        """Return removable audio volumes that are not configured sources."""
        if not platform_support.is_windows():
            return ()
        configured = {str(Path(root).resolve()).casefold() for root in self.config.source_dirs}
        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()
        for root in removable_drive_roots():
            resolved = root.resolve()
            key = str(resolved).casefold()
            if key in configured or key in seen:
                continue
            seen.add(key)
            status = self.volume_status(resolved)
            candidates.append({
                **status,
                "label": resolved.name or str(resolved),
                "configured": False,
            })
        return tuple(candidates)

    def _is_stable(self, path: Path) -> bool:
        size, mtime_ns = metadata_signature(path)
        observation = self.db.observe(str(path.resolve()), size, mtime_ns, self.clock())
        if observation["next_retry_at"] and observation["next_retry_at"] > self.clock():
            return False
        return self.clock() - observation["stable_since"] >= self.config.stable_window_seconds

    @staticmethod
    def _has_verified_local_copy(task: Any) -> bool:
        """Check the content-addressed inbox object without reading it.

        Imported objects are written atomically and verified against
        ``content_hash`` before the task leaves the importing stage.  Their
        path and byte count are therefore a safe, handle-free fast-path
        guard.  A missing or size-mismatched object deliberately falls back
        to the full source hash/copy path.
        """
        if not task["imported_at"] or not task["imported_path"] or not task["content_hash"]:
            return False
        try:
            imported = Path(task["imported_path"])
            return imported.is_file() and imported.stat().st_size == int(task["source_size"])
        except (OSError, TypeError, ValueError):
            return False

    def _fast_path_existing_source(self, metadata: dict[str, Any]) -> dict[str, Any] | None:
        """Return a duplicate action for a previously verified source.

        This intentionally uses only source ``stat`` metadata already
        collected by the scanner.  It must run before ``ingest_file`` because
        that method hashes the removable-media file by design.
        """
        task = self.db.task_for_source(
            metadata["source_path"], metadata["source_size"], metadata["source_mtime_ns"]
        )
        if task is None or (task["status"] == "failed" and task["failed_stage"] == "import"):
            return None
        if not self._has_verified_local_copy(task):
            return None
        seen_at = now_iso()
        self.db.touch_source(task["id"], metadata, seen_at)
        return {"action": "duplicate", "task_id": task["id"], "fast_path": True}

    def _task_values(self, content_hash: str, metadata: dict[str, Any]) -> dict[str, Any]:
        timestamp = now_iso()
        return {
            "id": uuid.uuid4().hex,
            "content_hash": content_hash,
            "original_filename": Path(metadata["source_path"]).name,
            "source_path": metadata["source_path"],
            "source_device_id": metadata.get("source_device_id"),
            "source_size": metadata["source_size"],
            "source_mtime_ns": metadata["source_mtime_ns"],
            "source_mtime": metadata["source_mtime"],
            "discovered_at": timestamp,
            "stage": "importing",
            "status": "running",
            "created_at": timestamp,
            "updated_at": timestamp,
        }

    def _source_for_root(self, root: Path, *, connected: bool) -> tuple[str, str]:
        """Return (source_id, device_id), registering provenance metadata.

        A filesystem number changes on remount and is unavailable while the
        recorder is unplugged.  Use the configured volume path instead so a
        disconnected source and its next connection retain one UI identity.
        This identifies a mounted source, not a hardware serial number.
        """
        root = root.resolve()
        now = now_iso()
        volume_root = volume_root_for(root)
        stable_key = f"filesystem-volume:{volume_root}"
        identity = device_info(root)
        device_id = "device-" + hashlib.sha256(stable_key.encode()).hexdigest()[:24]
        device_id = self.db.upsert_device({
            "id": device_id,
            "stable_key": stable_key,
            "manufacturer": identity["manufacturer"],
            # Never replace a previously identified model with a volume label
            # merely because the device is currently unplugged.
            "model": identity["model"] if connected else None,
            "volume_name": identity["volume"] or root.name,
            "connected": connected,
            "last_seen_at": now,
        })
        source_id = self.db.upsert_source({
            "id": "source-" + hashlib.sha256(str(root).encode()).hexdigest()[:24],
            "device_id": device_id,
            "display_name": root.name or str(root),
            "root_path": str(root),
            "volume_name": identity["volume"] or root.name,
            "connected": connected,
            "last_seen_at": now,
        })
        return source_id, device_id

    def _import_task(self, task: Any, path: Path, metadata: dict[str, Any], content_hash: str) -> Any:
        imported_dir = self.config.app_data_dir / "inbox"
        suffix = Path(metadata["source_path"]).suffix.lower() or ".audio"
        destination = imported_dir / f"{content_hash}{suffix}"
        try:
            if destination.is_file() and file_hash(destination) == content_hash:
                imported_path = destination
            else:
                imported_path = destination
                self.copy_func(path, destination, content_hash)
            after = source_metadata(path)
            if (
                after["source_size"] != metadata["source_size"]
                or after["source_mtime_ns"] != metadata["source_mtime_ns"]
                or file_hash(path) != content_hash
            ):
                raise IOError("导入期间来源文件发生变化或被移除")
        except Exception as error:
            self._fail(task["id"], "import", error)
            return None
        imported_at = now_iso()
        self.db.update_task(
            task["id"],
            imported_at=imported_at,
            imported_path=str(imported_path),
            stage="imported",
            status="succeeded",
            failed_stage=None,
            last_error=None,
            next_retry_at=None,
        )
        self.db.add_source(task["id"], metadata, imported_at, source_id=metadata.get("source_id"))
        return self.db.task_by_id(task["id"])

    def _recover_import(self, task: Any) -> Any | None:
        if task["imported_path"]:
            path = Path(task["imported_path"])
        else:
            # A crash can happen after the atomic inbox rename but before the
            # database commit. The content-addressed fallback makes that copy
            # discoverable on the next startup.
            suffix = Path(task["original_filename"]).suffix.lower() or ".audio"
            path = self.config.app_data_dir / "inbox" / f"{task['content_hash']}{suffix}"
        if not path.is_file():
            return None
        try:
            if file_hash(path) != task["content_hash"]:
                return None
        except OSError:
            return None
        if task["stage"] in {"importing", "discovered", "waiting"} or not task["imported_path"]:
            self.db.update_task(
                task["id"],
                imported_path=str(path),
                imported_at=task["imported_at"] or now_iso(),
                stage="imported",
                status="succeeded",
                last_error=None,
                failed_stage=None,
            )
            return self.db.task_by_id(task["id"])
        return task

    def ingest_file(
        self,
        path: Path,
        *,
        process: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        path = path.resolve()
        metadata = metadata or source_metadata(path)
        before_signature = (metadata["source_size"], metadata["source_mtime_ns"])
        content_hash = file_hash(path)
        after = source_metadata(path)
        if before_signature != (after["source_size"], after["source_mtime_ns"]):
            raise IOError("来源文件在校验时发生变化，稍后会重新检查")
        content_hash_after = file_hash(path)
        final_metadata = source_metadata(path)
        if content_hash_after != content_hash or (
            final_metadata["source_size"], final_metadata["source_mtime_ns"]
        ) != before_signature:
            raise IOError("来源文件在读取时发生变化，稍后会重新检查")

        task = self.db.task_by_hash(content_hash)
        if task is not None:
            if task["status"] == "failed" and task["failed_stage"] == "import":
                if task["next_retry_at"] and task["next_retry_at"] > self.clock():
                    return {"action": "waiting_retry", "task_id": task["id"]}
                task_id = task["id"]
                task = self.db.retry_task(task["id"], self.clock())
                task = self._import_task(task, path, metadata, content_hash)
                if task is None:
                    return {"action": "failed", "task_id": task_id}
                if process:
                    self.process_task(task["id"])
                return {"action": "retried", "task_id": task["id"]}
            if not self._has_verified_local_copy(task):
                repaired = self._import_task(task, path, metadata, content_hash)
                if repaired is None:
                    return {"action": "failed", "task_id": task["id"]}
                if process:
                    self.process_task(task["id"])
                return {"action": "reimported", "task_id": task["id"]}
            self.db.add_source(task["id"], metadata, now_iso(), source_id=metadata.get("source_id"))
            return {"action": "duplicate", "task_id": task["id"]}

        values = self._task_values(content_hash, metadata)
        self.db.create_task(values)
        task = self.db.task_by_id(values["id"])
        task = self._import_task(task, path, metadata, content_hash)
        if task is None:
            return {"action": "failed", "task_id": values["id"]}
        if process:
            self.process_task(task["id"])
        return {"action": "processed", "task_id": task["id"]}

    def _result_path(self, task: Any) -> Path:
        return Path(task["result_path"]) if task["result_path"] else self.config.app_data_dir / "results" / task["id"] / "transcript.json"

    def _load_result(self, task: Any) -> dict[str, Any] | None:
        result_path = self._result_path(task)
        if not result_path.is_file():
            return None
        try:
            import json

            with result_path.open("r", encoding="utf-8") as handle:
                result = json.load(handle)
            if not isinstance(result, dict) or result.get("content_hash") != task["content_hash"]:
                return None
            return result
        except (OSError, ValueError):
            return None

    def process_task(self, task_id: str) -> None:
        task = self.db.task_by_id(task_id)
        if task is None:
            raise KeyError(f"找不到任务 {task_id}")
        if task["status"] == "succeeded" and task["stage"] in {"completed", "no_speech"}:
            return
        started_at = task["started_at"] or now_iso()
        self.db.update_task(task_id, started_at=started_at, completed_at=None, duration_seconds=None)
        task = self.db.task_by_id(task_id)
        task = self._recover_import(task) or task
        if not task["imported_path"] or not Path(task["imported_path"]).is_file():
            self._fail(task_id, "import", IOError("本地导入副本不存在，无法开始转录"))
            return

        result = self._load_result(task)
        if result is None:
            self.db.update_task(task_id, stage="transcribing", status="running", failed_stage=None, last_error=None)
            task = self.db.task_by_id(task_id)
            try:
                result = self.transcriber.transcribe(
                    Path(task["imported_path"]),
                    task_id=task["id"],
                    content_hash=task["content_hash"],
                    source_filename=task["original_filename"],
                )
                from . import platform_support
                if self.config.local_diarization and self.config.include_speakers and platform_support.is_macos() and result.get("segments"):
                    from .diarization import LocalDiarizer
                    result = LocalDiarizer(self.config.app_data_dir, self.config.ffmpeg,
                                           num_speakers=self.config.diarization_num_speakers,
                                           language=self.config.language).apply(
                                               Path(task["imported_path"]), result)
                result_path = self._result_path(task)
                atomic_write_json(result_path, result)
                from .util import file_hash as calculate_hash

                self.db.update_task(task_id, result_path=str(result_path), result_hash=calculate_hash(result_path), stage="exporting", status="waiting")
            except Exception as error:
                if self.interruption_event and self.interruption_event.is_set():
                    self._mark_interrupted(task_id, "transcribe")
                else:
                    self._fail(task_id, "transcribe", error)
                return
            task = self.db.task_by_id(task_id)
        else:
            if not task["result_path"]:
                result_path = self._result_path(task)
                atomic_write_json(result_path, result)
                self.db.update_task(task_id, result_path=str(result_path), stage="exporting", status="waiting")
                task = self.db.task_by_id(task_id)

        self.db.update_task(task_id, stage="exporting", status="running", failed_stage=None, last_error=None)
        task = self.db.task_by_id(task_id)
        try:
            exported = self.exporter.export(task, result)
            final_stage = "completed" if str(result.get("text") or "").strip() else "no_speech"
            self.db.update_task(
                task_id,
                **exported,
                stage=final_stage,
                status="succeeded",
                failed_stage=None,
                last_error=None,
                next_retry_at=None,
                completed_at=now_iso(),
                duration_seconds=self._duration_seconds(started_at),
            )
            # Topic generation is optional post-processing.  Its errors are
            # persisted in recording_titles and never turn a good transcript
            # into a failed transcription task.
            if self.title_service is not None:
                try:
                    self.title_service.generate_for_task(task_id)
                except Exception:
                    pass
            if final_stage == "completed":
                self._emit_transcription_completed(task_id)
        except Exception as error:
            if self.interruption_event and self.interruption_event.is_set():
                self._mark_interrupted(task_id, "export")
            else:
                self._fail(task_id, "export", error)

    def _mark_interrupted(self, task_id: str, stage: str) -> None:
        """Leave an intentional shutdown in a recoverable state."""
        if stage == "transcribe":
            values = {"stage": "imported", "status": "succeeded"}
        else:
            values = {"stage": "exporting", "status": "waiting"}
        self.db.update_task(
            task_id,
            **values,
            failed_stage=None,
            last_error=None,
            next_retry_at=None,
            completed_at=None,
            duration_seconds=None,
        )

    def _fail(self, task_id: str, stage: str, error: BaseException) -> None:
        task = self.db.task_by_id(task_id)
        retry_count = int(task["retry_count"] or 0) if task else 0
        delay = self.config.retry_backoff_seconds * max(1, min(retry_count + 1, 6))
        started_at = task["started_at"] if task and task["started_at"] else now_iso()
        prefix = {
            "import": "导入失败。录音笔可能在复制或校验期间断开；原件未修改，重新插入后会自动重试。",
            "transcribe": "转录失败。已保留本地音频，可以重试。",
            "export": "结果导出失败。已保留本地音频，可以重试。",
        }.get(stage, "处理失败，可以重试。")
        detail = short_error(error)
        self.db.update_task(
            task_id,
            stage="failed",
            status="failed",
            failed_stage=stage,
            last_error=f"{prefix} 详情：{detail}" if detail else prefix,
            retry_count=retry_count + 1,
            next_retry_at=self.clock() + delay,
            started_at=started_at,
            completed_at=now_iso(),
            duration_seconds=self._duration_seconds(started_at),
        )

    @staticmethod
    def _duration_seconds(started_at: str) -> float:
        try:
            started = datetime.fromisoformat(started_at)
            return round(max(0.0, (datetime.now().astimezone() - started).total_seconds()), 3)
        except (TypeError, ValueError):
            return 0.0

    def _emit_transcription_completed(self, task_id: str) -> None:
        """Enqueue the thin completion event; delivery never touches task state."""
        try:
            if not self.event_hook.config.enabled:
                return
            task = self.db.task_by_id(task_id)
            if task is None or task["stage"] != "completed" or task["status"] != "succeeded":
                return
            library_id = self.db.get_state("library_id")
            if not library_id:
                return
            self.event_hook.emit(
                EVENT_TRANSCRIPTION_COMPLETED,
                library_id=str(library_id),
                recording_key=str(task["content_hash"]),
                transcript_revision=task["transcript_hash"] or None,
            )
        except Exception as error:
            import logging

            logging.getLogger("plugscribe.event_hook").warning(
                json.dumps({
                    "kind": "event_hook",
                    "level": "warning",
                    "code": "event_hook.emit_failed",
                    "target": "pipeline",
                    "event_id": None,
                    "detail": f"{type(error).__name__}: {error}"[:1000],
                }, ensure_ascii=False, separators=(",", ":"))
            )

    def scan_once(
        self,
        only_file: Path | None = None,
        *,
        process: bool = True,
        source_root: Path | None = None,
    ) -> dict[str, Any]:
        roots = (source_root.resolve(),) if source_root is not None else self.scan_roots()
        if only_file is not None:
            path = only_file.resolve()
            matching = [root for root in roots if path == root.resolve() or root.resolve() in path.parents]
            if not matching:
                raise ValueError("--file 必须位于配置的 sources 内")
            roots = (matching[0],)
        actions: list[dict[str, str]] = []
        all_seen_paths: set[str] = set()
        pending_volumes: list[dict[str, Any]] = []
        available = False
        files_seen = 0
        for root in roots:
            source_id, device_id = self._source_for_root(root, connected=root.is_dir())
            self.db.mark_source_presence(source_id, connected=root.is_dir())
            status = self.volume_status(root)
            if status["needs_confirmation"]:
                pending_volumes.append({**status, "source_id": source_id})
                continue
            if not root.is_dir():
                continue
            available = True
            if only_file is not None:
                path = only_file.resolve()
                if not path.is_file():
                    raise FileNotFoundError(f"找不到音频文件：{path}")
                if path.suffix.lower() not in self.config.extensions:
                    raise ValueError(f"不支持的音频扩展名：{path.suffix}")
                paths = [path]
            else:
                paths = list(iter_files(root, self.config.extensions))
            for path in paths:
                all_seen_paths.add(str(path.resolve()))
                files_seen += 1
                try:
                    if not self._is_stable(path):
                        actions.append({"action": "waiting_stable", "path": str(path), "source_id": source_id})
                        continue
                    metadata = source_metadata(path)
                    metadata["source_id"] = source_id
                    metadata["source_device_id"] = device_id
                    action = self._fast_path_existing_source(metadata)
                    if action is None:
                        action = self.ingest_file(path, process=process, metadata=metadata)
                    self.db.clear_observation_error(str(path.resolve()))
                    action["path"] = str(path)
                    action["source_id"] = source_id
                    actions.append(action)
                except (OSError, IOError) as error:
                    next_retry = self.clock() + self.config.retry_backoff_seconds * 2
                    self.db.observation_error(str(path.resolve()), short_error(error), next_retry)
                    actions.append({"action": "failed", "path": str(path), "source_id": source_id, "error": short_error(error)})
        if only_file is None:
            self.db.prune_observations(all_seen_paths)
        return {
            "source_available": available,
            "files_seen": files_seen,
            "actions": actions,
            "pending_volumes": pending_volumes,
            "message": "等待设备：来源目录不可用" if not available else "",
        }

    def retry(self, task_id: str | None = None) -> list[str]:
        tasks = [self.db.task_by_id(task_id)] if task_id else self.db.list_failed()
        processed: list[str] = []
        for task in tasks:
            if task is None:
                raise KeyError(f"找不到任务 {task_id}")
            self.db.retry_task(task["id"], self.clock())
            self.process_task(task["id"])
            processed.append(task["id"])
        return processed

    def retranscribe(self, task_id: str) -> list[str]:
        """Run a completed task again with the currently active transcriber."""
        task = self.db.task_by_id(task_id)
        if task is None:
            raise KeyError(f"找不到任务 {task_id}")
        if task["status"] != "succeeded" or task["stage"] not in {"completed", "no_speech"}:
            raise ValueError("只有已完成的任务可以重新转录；失败任务请使用重试")
        imported_path = Path(task["imported_path"] or "")
        if not imported_path.is_file():
            raise IOError("本地导入副本不存在，无法重新转录")

        # A new result path invalidates the old cache without deleting it.  The
        # exported files keep their normal names and are refreshed after the
        # new transcription succeeds.
        attempt = int(task["retry_count"] or 0) + 1
        result_root = self.config.app_data_dir / "results" / task_id
        result_path = result_root / f"attempt-{attempt}" / "transcript.json"
        while result_path.exists():
            attempt += 1
            result_path = result_root / f"attempt-{attempt}" / "transcript.json"
        start_new_attempt = getattr(self.transcriber, "start_new_attempt", None)
        if start_new_attempt is not None:
            start_new_attempt(task_id)
        self.db.prepare_retranscription(task_id, str(result_path), self.clock())
        self.process_task(task_id)
        return [task_id]

    def recover(self) -> list[str]:
        recovered: list[str] = []
        for task in self.db.list_tasks():
            if task["status"] == "succeeded" and task["stage"] in {"completed", "no_speech"}:
                continue
            if task["status"] == "failed":
                continue
            self.process_task(task["id"])
            recovered.append(task["id"])
        return recovered

    def run_forever(self) -> None:
        while True:
            self.recover()
            self.scan_once()
            time.sleep(self.config.scan_interval_seconds)
