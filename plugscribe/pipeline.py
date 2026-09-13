from __future__ import annotations

import time
import uuid
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Any, Callable

from .config import Config
from .db import Database
from .export import Exporter
from .transcription import build_transcriber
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


class Pipeline:
    def __init__(
        self,
        config: Config,
        *,
        transcriber: Any | None = None,
        exporter: Exporter | None = None,
        copy_func: Callable[[Path, Path, str | None], str] | None = None,
        clock: Callable[[], float] = time.time,
        interruption_event: Event | None = None,
    ):
        self.config = config
        self.config.app_data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(self.config.app_data_dir / "plugscribe.sqlite3")
        self.transcriber = transcriber or build_transcriber(config)
        self.exporter = exporter or Exporter(
            config.output_dir,
            formats=config.output_formats,
            include_timestamps=config.include_timestamps,
            include_speakers=config.include_speakers,
        )
        self.copy_func = copy_func or atomic_copy_verified
        self.clock = clock
        self.interruption_event = interruption_event

    def _is_stable(self, path: Path) -> bool:
        size, mtime_ns = metadata_signature(path)
        observation = self.db.observe(str(path.resolve()), size, mtime_ns, self.clock())
        if observation["next_retry_at"] and observation["next_retry_at"] > self.clock():
            return False
        return self.clock() - observation["stable_since"] >= self.config.stable_window_seconds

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
        self.db.add_source(task["id"], metadata, imported_at)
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

    def ingest_file(self, path: Path, *, process: bool = True) -> dict[str, str]:
        path = path.resolve()
        metadata = source_metadata(path)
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
            self.db.add_source(task["id"], metadata, now_iso())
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
            self.db.update_task(
                task_id,
                **exported,
                stage="completed" if str(result.get("text") or "").strip() else "no_speech",
                status="succeeded",
                failed_stage=None,
                last_error=None,
                next_retry_at=None,
                completed_at=now_iso(),
                duration_seconds=self._duration_seconds(started_at),
            )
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

    def scan_once(self, only_file: Path | None = None, *, process: bool = True) -> dict[str, Any]:
        if not self.config.source_dir.is_dir():
            self.db.prune_observations(set())
            return {"source_available": False, "files_seen": 0, "actions": [], "message": "等待设备：来源目录不可用"}
        actions: list[dict[str, str]] = []
        if only_file is not None:
            path = only_file.resolve()
            try:
                path.relative_to(self.config.source_dir.resolve())
            except ValueError as error:
                raise ValueError("--file 必须位于配置的 source_dir 内") from error
            if not path.is_file():
                raise FileNotFoundError(f"找不到音频文件：{path}")
            if path.suffix.lower() not in self.config.extensions:
                raise ValueError(f"不支持的音频扩展名：{path.suffix}")
            paths = [path]
        else:
            paths = list(iter_files(self.config.source_dir, self.config.extensions))
        files_seen = 0
        seen_paths = {str(path.resolve()) for path in paths}
        if only_file is None:
            self.db.prune_observations(seen_paths)
        for path in paths:
            files_seen += 1
            try:
                if not self._is_stable(path):
                    actions.append({"action": "waiting_stable", "path": str(path)})
                    continue
                action = self.ingest_file(path, process=process)
                self.db.clear_observation_error(str(path.resolve()))
                action["path"] = str(path)
                actions.append(action)
            except (OSError, IOError) as error:
                next_retry = self.clock() + self.config.retry_backoff_seconds * 2
                self.db.observation_error(str(path.resolve()), short_error(error), next_retry)
                actions.append({"action": "failed", "path": str(path), "error": short_error(error)})
        return {"source_available": True, "files_seen": files_seen, "actions": actions}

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
