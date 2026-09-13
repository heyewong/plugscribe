from __future__ import annotations

import os
import queue
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from .config import Config, expand_path, load_optional
from .lock import SingleInstanceLock
from .pipeline import Pipeline
from .preflight import run_preflight
from .startup import enabled as login_start_enabled, set_enabled as set_login_start_enabled
from .util import atomic_write_json, now_iso, short_error


class MacNotifier:
    """Best-effort native notification delivery with no effect on task state."""

    def __call__(self, title: str, body: str, action_url: str | None = None) -> None:
        terminal_notifier = shutil.which("terminal-notifier")
        if terminal_notifier:
            command = [terminal_notifier, "-title", title, "-message", body]
            if action_url:
                command.extend(["-open", action_url])
            subprocess.run(command, check=False, capture_output=True, text=True)
            return
        script_title = title.replace("\\", "\\\\").replace('"', '\\"')
        script_body = body.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.run(
            ["osascript", "-e", f'display notification "{script_body}" with title "{script_title}"'],
            check=False,
            capture_output=True,
            text=True,
        )


class AppService:
    """The single application boundary shared by the worker and local UI."""

    def __init__(
        self,
        config_path: str | Path,
        *,
        initial_config: Config | None = None,
        pipeline_factory: Callable[[Config], Pipeline] | None = None,
        notifier: Callable[[str, str, str | None], None] | None = None,
        opener: Callable[[Path], None] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.config_path = expand_path(config_path)
        self._pipeline_factory = pipeline_factory or (lambda config: Pipeline(config))
        self._notifier = notifier or MacNotifier()
        self._opener = opener or (lambda path: subprocess.Popen(["open", str(path)]))
        self._clock = clock
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._actions: queue.Queue[dict[str, Any]] = queue.Queue()
        self._worker_thread: threading.Thread | None = None
        self._instance_lock: SingleInstanceLock | None = None
        self.worker_start_count = 0
        self._worker_status = "stopped"
        self._worker_error: str | None = None
        self._dashboard_url = "http://127.0.0.1:8765/"
        self._memory_actions: dict[str, dict[str, Any]] = {}
        self._config: Config | None = initial_config
        self._config_error: str | None = None
        self._pipeline: Pipeline | None = None
        if initial_config is not None:
            self._activate(initial_config)
        else:
            self._load_from_disk()

    @property
    def config(self) -> Config | None:
        with self._lock:
            return self._config

    @property
    def database(self):
        with self._lock:
            return self._pipeline.db if self._pipeline else None

    @property
    def configured(self) -> bool:
        return self.config is not None and self.database is not None

    @property
    def config_error(self) -> str | None:
        with self._lock:
            return self._config_error

    @property
    def worker_status(self) -> str:
        with self._lock:
            return self._worker_status

    def set_dashboard_url(self, url: str) -> None:
        with self._lock:
            self._dashboard_url = url.rstrip("/") + "/"

    def _set_worker_status(self, status: str, error: str | None = None) -> None:
        with self._lock:
            self._worker_status = status
            self._worker_error = error
            pipeline = self._pipeline
        if pipeline:
            pipeline.db.set_state("worker_status", status)
            pipeline.db.set_state("worker_last_heartbeat", now_iso())
            if error:
                pipeline.db.set_state("worker_error", error)

    def _activate(self, config: Config) -> None:
        try:
            pipeline = self._pipeline_factory(config)
        except (OSError, ValueError, RuntimeError) as error:
            with self._lock:
                self._config = config
                self._pipeline = None
                self._config_error = short_error(error)
            return
        pipeline.interruption_event = self._stop
        with self._lock:
            self._config = config
            self._pipeline = pipeline
            self._config_error = None
        pipeline.db.set_state("config_version", 2)
        pipeline.db.set_state("worker_status", "stopped")

    def _load_from_disk(self) -> None:
        config, error = load_optional(self.config_path)
        if config is None:
            with self._lock:
                self._config = None
                self._pipeline = None
                self._config_error = error
            return
        # A persisted dangerous boundary is shown in setup instead of being
        # allowed to start a worker that could scan its own output.
        check = run_preflight(config.to_dict(), self.config_path)
        boundary_errors = [item for item in check["items"] if item["key"] == "path_boundary" and item["status"] == "error"]
        if boundary_errors:
            with self._lock:
                self._config = config
                self._pipeline = None
                self._config_error = boundary_errors[0]["message"]
            return
        self._activate(config)

    def start(self) -> None:
        with self._lock:
            if self._worker_thread and self._worker_thread.is_alive():
                return
            if self._pipeline is None:
                return
            instance_lock = SingleInstanceLock(self._pipeline.config.app_data_dir / "worker.lock")
            instance_lock.__enter__()
            self._instance_lock = instance_lock
            self._stop.clear()
            self._wake.clear()
            self._worker_status = "starting"
            self.worker_start_count += 1
            self._worker_thread = threading.Thread(target=self._worker_loop, name="plugscribe-worker", daemon=True)
            self._worker_thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._worker_thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        thread_alive = bool(thread and thread.is_alive())
        with self._lock:
            if self._worker_thread is thread and not thread_alive:
                self._worker_thread = None
            if thread_alive:
                self._worker_status = "stopping"
            elif self._worker_status != "error":
                self._worker_status = "stopped"
            instance_lock = self._instance_lock
            if not thread_alive:
                self._instance_lock = None
        # Keep the lock while a long-running transcription is still finishing.
        # The process-level lock is released automatically if the app exits.
        if instance_lock is not None and not thread_alive:
            instance_lock.__exit__(None, None, None)
        pipeline = self._pipeline
        if pipeline and not thread_alive:
            pipeline.db.set_state("worker_status", "stopped")

    def _record_action(self, action_id: str, action_type: str, task_id: str | None, message: str) -> None:
        values = {
            "id": action_id,
            "action_type": action_type,
            "task_id": task_id,
            "status": "queued",
            "message": message,
            "created_at": now_iso(),
        }
        self._memory_actions[action_id] = dict(values)
        database = self.database
        if database:
            database.create_action(values)

    def _finish_action(self, action_id: str, *, message: str, error: str | None = None) -> None:
        values = {"status": "failed" if error else "succeeded", "message": message,
                  "error": error, "completed_at": now_iso()}
        if action_id in self._memory_actions:
            self._memory_actions[action_id].update(values)
        database = self.database
        if database:
            database.update_action(action_id, **values)

    def enqueue(self, action_type: str, *, task_id: str | None = None) -> dict[str, Any]:
        if self.database is None:
            return {"accepted": False, "action_id": None, "task_id": task_id,
                    "message": "请先完成设置", "error": "未配置"}
        if self._stop.is_set() or self.worker_status in {"stopping", "stopped", "error"}:
            return {"accepted": False, "action_id": None, "task_id": task_id,
                    "message": "应用当前未运行", "error": "后台 worker 未运行或正在停止"}
        action_id = uuid.uuid4().hex
        message = {"scan": "已加入扫描队列", "retry": "已加入重试队列", "reload": "设置已保存，正在应用"}.get(
            action_type, "已加入处理队列"
        )
        self._record_action(action_id, action_type, task_id, message)
        self._actions.put({"id": action_id, "type": action_type, "task_id": task_id})
        self._wake.set()
        return {"accepted": True, "action_id": action_id, "task_id": task_id, "message": message, "error": None}

    def preflight(self, values: dict[str, Any], *, preserve_existing: bool = False) -> dict[str, Any]:
        if preserve_existing and self.config is not None:
            merged = self.config.to_dict()
            merged.update(values)
            values = merged
        return run_preflight(values, self.config_path)

    def login_start(self, value: bool) -> dict[str, Any]:
        config = self.config
        result = set_login_start_enabled(value, config_path=self.config_path, app_data_dir=config.app_data_dir if config else None)
        database = self.database
        if database:
            database.set_state("login_start_error", result.get("error") or "")
        return result

    def choose_path(self, kind: str) -> dict[str, Any]:
        if kind not in {"source_dir", "output_dir", "model_path", "minimax_api_key_file"}:
            return {"accepted": False, "action_id": None, "task_id": None, "message": "选择类型无效", "error": "只允许选择来源目录、输出目录、模型文件或 API Key 文件"}
        is_file = kind in {"model_path", "minimax_api_key_file"}
        prompt = {
            "source_dir": "选择录音来源目录",
            "output_dir": "选择输出目录",
            "model_path": "选择本地模型文件",
            "minimax_api_key_file": "选择 MiniMax API Key 文件",
        }[kind]
        script_prompt = prompt.replace('"', '\\"')
        chooser = "choose file" if is_file else "choose folder"
        try:
            result = subprocess.run(
                ["osascript", "-e", f'POSIX path of ({chooser} with prompt "{script_prompt}")'],
                capture_output=True, text=True, check=False,
            )
        except OSError as error:
            return {"accepted": False, "action_id": None, "task_id": None, "message": "无法打开目录选择器", "error": short_error(error)}
        if result.returncode != 0 or not result.stdout.strip():
            return {"accepted": False, "action_id": None, "task_id": None, "message": f"已取消选择{'文件' if is_file else '目录'}", "error": f"未选择{'文件' if is_file else '目录'}"}
        selected = str(Path(result.stdout.strip()).expanduser().resolve())
        return {"accepted": True, "action_id": None, "task_id": None, "message": f"已选择{'文件' if is_file else '目录'}", "error": None, "kind": kind, "path": selected}

    def choose_directory(self, kind: str) -> dict[str, Any]:
        """Compatibility wrapper for callers that only offer directories."""
        return self.choose_path(kind)

    def save_configuration(self, values: dict[str, Any], *, preserve_existing: bool = False) -> dict[str, Any]:
        if preserve_existing and self.config is not None:
            merged = self.config.to_dict()
            merged.update(values)
            values = merged
        result = self.preflight(values, preserve_existing=preserve_existing)
        if not result["ok"]:
            return {"accepted": False, "action_id": None, "task_id": None,
                    "message": "预检未通过，设置尚未保存", "error": "请先处理标记为错误的项目",
                    "preflight": result}
        config = Config.from_dict(values, base_dir=self.config_path.parent)
        atomic_write_json(self.config_path, config.to_dict())
        action_id = uuid.uuid4().hex
        worker_alive = bool(self._worker_thread and self._worker_thread.is_alive())
        if self.database is None or not worker_alive:
            self._activate(config)
            self._record_action(action_id, "reload", None, "设置已应用")
            self._finish_action(action_id, message="设置已应用")
            self.start()
        else:
            self._record_action(action_id, "reload", None, "设置已保存，正在应用")
            self._actions.put({"id": action_id, "type": "reload", "task_id": None})
            self._wake.set()
        return {"accepted": True, "action_id": action_id, "task_id": None,
                "message": "设置已保存，正在应用", "error": None, "preflight": result}

    def open_task_path(self, task_id: str, kind: str) -> dict[str, Any]:
        config = self.config
        database = self.database
        if kind not in {"markdown", "txt", "srt", "output"}:
            return {"accepted": False, "action_id": None, "task_id": task_id, "message": "打开操作参数无效", "error": "只允许打开 Markdown、TXT、SRT 或输出目录"}
        if config is None or database is None:
            return {"accepted": False, "action_id": None, "task_id": task_id, "message": "请先完成设置", "error": "未配置"}
        task = database.task_by_id(task_id)
        if task is None:
            return {"accepted": False, "action_id": None, "task_id": task_id, "message": "找不到任务", "error": "任务不存在"}
        raw_by_kind = {
            "markdown": task["markdown_path"],
            "txt": task["txt_path"],
            "srt": task["srt_path"],
            "output": task["output_dir"],
        }
        raw = raw_by_kind[kind]
        if not raw:
            return {"accepted": False, "action_id": None, "task_id": task_id, "message": "结果尚未生成", "error": "路径不存在"}
        target = Path(raw).resolve(strict=False)
        root = config.output_dir.resolve(strict=False)
        if target != root and root not in target.parents:
            return {"accepted": False, "action_id": None, "task_id": task_id, "message": "结果路径不安全", "error": "路径超出输出目录"}
        if kind in {"markdown", "txt", "srt"} and not target.is_file():
            return {"accepted": False, "action_id": None, "task_id": task_id, "message": f"{kind.upper()} 文件不存在", "error": "文件不存在"}
        if kind == "output" and not target.is_dir():
            return {"accepted": False, "action_id": None, "task_id": task_id, "message": "输出目录不存在", "error": "目录不存在"}
        action_id = uuid.uuid4().hex
        self._record_action(action_id, f"open_{kind}", task_id, "正在打开")
        try:
            self._opener(target)
        except (OSError, RuntimeError) as error:
            message = short_error(error)
            self._finish_action(action_id, message="打开失败", error=message)
            return {"accepted": False, "action_id": action_id, "task_id": task_id, "message": "打开失败", "error": message}
        self._finish_action(action_id, message="已打开")
        return {"accepted": True, "action_id": action_id, "task_id": task_id, "message": "已打开", "error": None}

    def action(self, action_id: str) -> dict[str, Any] | None:
        database = self.database
        cached = self._memory_actions.get(action_id)
        row = database.action_by_id(action_id) if database else None
        return {**dict(row), **cached} if row and cached else (dict(row) if row else (dict(cached) if cached else None))

    def snapshot(self) -> dict[str, Any]:
        config = self.config
        database = self.database
        if config is None or database is None:
            return {"configured": False, "config_path": str(self.config_path), "config_error": self.config_error,
                    "dashboard": {"healthy": True}, "worker": {"status": "stopped"}}
        from .ui import build_snapshot

        with self._lock:
            runtime = {
                "dashboard_healthy": True,
                "worker_status": self._worker_status,
                "worker_error": self._worker_error,
                "worker_starts": self.worker_start_count,
                "login_start_error": database.get_state("login_start_error", ""),
                "login_start_enabled": login_start_enabled(),
            }
        snapshot = build_snapshot(config, database, runtime=runtime)
        snapshot["settings"]["login_start"] = login_start_enabled()
        return snapshot

    def _run_scan(self) -> dict[str, Any]:
        pipeline = self._pipeline
        if pipeline is None:
            return {"source_available": False, "files_seen": 0, "actions": [], "message": "请先完成设置"}
        database = pipeline.db
        batch_id = uuid.uuid4().hex
        started_at = now_iso()
        database.create_batch(batch_id, started_at)
        database.set_state("scan_started_at", started_at)
        try:
            # Import every candidate first. This lets the app tell the user
            # that the device can be ejected before any long transcription
            # starts; transcription only reads the verified local copies.
            result = pipeline.scan_once(process=False)
        except Exception as error:
            result = {"source_available": False, "files_seen": 0, "actions": [], "message": short_error(error)}
        actions = result.get("actions") or []
        waiting = sum(1 for action in actions if action.get("action") == "waiting_stable")
        duplicates = sum(1 for action in actions if action.get("action") == "duplicate")
        imported = sum(1 for action in actions if action.get("action") in {"processed", "retried"})
        import_failed = sum(1 for action in actions if action.get("action") == "failed")
        finished_at = now_iso()
        database.finish_batch(
            batch_id,
            finished_import_at=finished_at,
            source_available=1 if result.get("source_available") else 0,
            files_seen=int(result.get("files_seen") or 0),
            new_recordings=imported,
            duplicates=duplicates,
            waiting_stable=waiting,
            import_failed=import_failed,
        )
        database.set_state("last_scan_at", finished_at)
        database.set_state("last_scan_message", result.get("message") or "扫描完成")
        imported_task_ids = [
            str(action["task_id"])
            for action in actions
            if action.get("action") in {"processed", "retried"} and action.get("task_id")
        ]
        batch_notification_key: str | None = None
        if (result.get("source_available") and imported > 0 and waiting == 0 and import_failed == 0):
            event_key = f"batch-imported:{batch_id}"
            batch_notification_key = event_key
            if database.create_notification({
                "id": uuid.uuid4().hex, "event_key": event_key, "event_type": "batch_imported",
                "batch_id": batch_id, "title": "PlugScribe 已导入录音",
                "body": f"本批次已安全导入 {imported} 个新录音，可以弹出设备。", "action_url": self._dashboard_url,
                "created_at": finished_at,
            }):
                database.finish_batch(batch_id, import_notification_sent_at=None)
        self._dispatch_notifications(database)
        if batch_notification_key:
            notification = database.notification_for_event(batch_notification_key)
            if notification and notification["sent_at"]:
                database.finish_batch(batch_id, import_notification_sent_at=notification["sent_at"])

        # Only after the batch import notification has been attempted do we
        # begin the potentially long-running local transcription work.
        for task_id in imported_task_ids:
            pipeline.process_task(task_id)
            self._queue_task_notification(database, task_id)
            self._dispatch_notifications(database)
        return {**result, "batch_id": batch_id}

    def _queue_task_notification(self, database: Any, task_id: str) -> None:
        task = database.task_by_id(task_id)
        if task is None:
            return
        if task["status"] == "succeeded" and task["stage"] in {"completed", "no_speech"}:
            event_key = f"task-completed:{task_id}:{task['retry_count']}"
            database.create_notification({
                "id": uuid.uuid4().hex, "event_key": event_key, "event_type": "task_completed",
                "task_id": task_id, "title": "PlugScribe 转录完成",
                "body": str(task["original_filename"]),
                "action_url": f"{self._dashboard_url}#task-{task_id}", "created_at": now_iso(),
            })
        elif task["status"] == "failed":
            event_key = f"task-failed:{task_id}:{task['retry_count']}"
            database.create_notification({
                "id": uuid.uuid4().hex, "event_key": event_key, "event_type": "task_failed",
                "task_id": task_id, "title": "PlugScribe 处理失败",
                "body": f"{task['original_filename']}：{task['last_error'] or '未知错误'}",
                "action_url": f"{self._dashboard_url}#task-{task_id}", "created_at": now_iso(),
            })

    def _dispatch_notifications(self, database: Any) -> None:
        for notification in database.pending_notifications():
            try:
                self._notifier(notification["title"], notification["body"], notification["action_url"])
            except Exception as error:  # Notification failure must not change task state.
                database.mark_notification_failed(notification["id"], short_error(error))
            else:
                database.mark_notification_sent(notification["id"])

    def _reload(self) -> None:
        config, error = load_optional(self.config_path)
        if config is None:
            with self._lock:
                self._config_error = error or "配置文件不存在"
            raise ValueError(self._config_error)
        check = run_preflight(config.to_dict(), self.config_path)
        errors = [item["message"] for item in check["items"] if item["status"] == "error"]
        if errors:
            raise ValueError("；".join(errors))
        self._activate(config)

    def _execute(self, action: dict[str, Any]) -> None:
        action_id = action["id"]
        try:
            if action["type"] == "scan":
                result = self._run_scan()
                self._finish_action(action_id, message=f"扫描完成：发现 {result.get('files_seen', 0)} 个文件")
            elif action["type"] == "retry":
                pipeline = self._pipeline
                if pipeline is None:
                    raise ValueError("请先完成设置")
                ids = pipeline.retry(action.get("task_id"))
                for task_id in ids:
                    self._queue_task_notification(pipeline.db, task_id)
                self._dispatch_notifications(pipeline.db)
                self._finish_action(action_id, message=f"已处理重试任务：{len(ids)} 个")
            elif action["type"] == "reload":
                self._reload()
                self._finish_action(action_id, message="设置已应用")
            else:
                raise ValueError(f"不支持的操作：{action['type']}")
        except Exception as error:
            message = short_error(error)
            self._finish_action(action_id, message="操作失败", error=message)
            with self._lock:
                self._worker_error = message

    def _worker_loop(self) -> None:
        self._set_worker_status("running")
        pipeline = self._pipeline
        if pipeline:
            try:
                recovered = pipeline.recover()
                for task_id in recovered:
                    self._queue_task_notification(pipeline.db, task_id)
                self._dispatch_notifications(pipeline.db)
            except Exception as error:
                with self._lock:
                    self._worker_error = short_error(error)
        next_scan = 0.0
        try:
            while not self._stop.is_set():
                try:
                    action = self._actions.get_nowait()
                except queue.Empty:
                    action = None
                if action is not None:
                    self._execute(action)
                    continue
                pipeline = self._pipeline
                interval = pipeline.config.scan_interval_seconds if pipeline else 10.0
                if self._clock() >= next_scan:
                    self._run_scan()
                    next_scan = self._clock() + interval
                    if self._stop.is_set():
                        break
                    continue
                self._wake.wait(timeout=max(0.05, min(interval, next_scan - self._clock())))
                self._wake.clear()
                if self._pipeline is not pipeline:
                    next_scan = 0.0
                if self._pipeline:
                    self._pipeline.db.set_state("worker_last_heartbeat", now_iso())
        except Exception as error:
            self._set_worker_status("error", short_error(error))
            return
        self._set_worker_status("stopped")


def run_app(config_path: str | Path, *, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False) -> None:
    from .ui import create_server
    import webbrowser

    service = AppService(config_path)
    server = create_server(service, host=host, port=port)
    service.set_dashboard_url(f"http://{host}:{server.server_port}/")
    service.start()
    url = f"http://{host}:{server.server_port}/"
    print(f"PlugScribe 应用：{url}")
    print("浏览器关闭不会停止后台处理；按 Ctrl-C 退出应用。")
    if open_browser:
        threading.Timer(0.2, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    finally:
        server.shutdown()
        server.server_close()
        service.stop()
