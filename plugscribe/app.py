from __future__ import annotations

import os
import json
import queue
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from .config import Config, EventHookConfig, McpConfig, expand_path, load_optional
from .lock import SingleInstanceLock
from .pipeline import Pipeline
from .preflight import run_preflight
from .startup import enabled as login_start_enabled, set_enabled as set_login_start_enabled
from . import channels, desktop_exit, update_replace
from .update_check import UpdateChecker
from .update_install import InstallError, download_installer, launch_installer
from .util import atomic_write_json, now_iso, short_error
from .volume_identity import volume_identity, volume_is_removable
from . import runtime_endpoint


def release_version() -> str:
    """Read the installed build label, rather than the base package version."""
    import json
    import plistlib
    from . import __version__
    package = Path(__file__).resolve().parent
    plist = package.parents[2] / "Info.plist"
    if plist.is_file():
        with plist.open("rb") as handle:
            return str(plistlib.load(handle)["PlugScribeReleaseVersion"])
    metadata = package / "release.json"
    if metadata.is_file():
        return str(json.loads(metadata.read_text(encoding="utf-8-sig"))["version"])
    return f"{__version__}（开发版）"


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


class WindowsNotifier:
    """Notifications are optional on Windows; keep backend side-effect free."""
    def __call__(self, title: str, body: str, action_url: str | None = None) -> None:
        return None


def default_notifier():
    return WindowsNotifier() if os.name == "nt" else MacNotifier()


def default_opener(path: Path) -> None:
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["open", str(path)])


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
        credential_store: Any | None = None,
        clock: Callable[[], float] = time.time,
        update_downloader: Callable[..., Path] | None = None,
    ):
        self.config_path = expand_path(config_path)
        self._pipeline_factory = pipeline_factory
        self._notifier = notifier or default_notifier()
        self._opener = opener or default_opener
        self._clock = clock
        self._update_downloader = update_downloader or download_installer
        self.update_checker = UpdateChecker(release_version, channel_provider=self.update_channel)
        self._update_lock = threading.Lock()
        self._update_download: dict[str, Any] = {
            "state": "idle", "received": 0, "total": 0, "version": None, "feed": None, "error": None, "path": None,
        }
        self._update_prefetch_attempted: set[str] = set()
        if credential_store is None:
            from .credentials import default_credential_store, development_credential_store
            credential_store = development_credential_store() or default_credential_store()
        self._credential_store = credential_store
        if self._pipeline_factory is None:
            self._pipeline_factory = lambda config: Pipeline(config, credential_store=self._credential_store)
        try:
            self._title_credentials_configured = bool(self._credential_store.get("deepseek"))
        except (OSError, ValueError, PermissionError):
            self._title_credentials_configured = False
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
        self._apply_pending_channel()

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
            if self._pipeline is not None:
                self._pipeline.api_base_url = self._dashboard_url.rstrip("/")
        self._publish_runtime_endpoint()

    def _publish_runtime_endpoint(self, config: Config | None = None) -> None:
        selected = config if config is not None else self.config
        if selected is None:
            return
        database = self.database
        library_id = database.get_state("library_id") if database is not None else None
        try:
            runtime_endpoint.publish(
                selected.app_data_dir,
                api_base_url=self._dashboard_url.rstrip("/"),
                library_id=library_id,
            )
        except OSError:
            # This record is a convenience for the optional MCP server; it
            # must never make the main local service fail.
            pass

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
        pipeline.api_base_url = self._dashboard_url.rstrip("/")
        if config.title_enabled:
            from .titles import DeepSeekTitleGenerator, TitleService
            generator = DeepSeekTitleGenerator(self._credential_store, model=config.title_model)
            pipeline.title_service = TitleService(pipeline.db, generator)
        with self._lock:
            self._config = config
            self._pipeline = pipeline
            self._config_error = None
        pipeline.db.set_state("config_version", 3)
        pipeline.db.set_state("worker_status", "stopped")
        self._publish_runtime_endpoint(config)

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
        check = run_preflight(config.to_dict(), self.config_path, credential_store=self._credential_store)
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
            # A pending-swap marker only matters while the native shell decides
            # whether to quit; leftover markers from an interrupted update must
            # not make a later backend exit look like an update.  The same
            # applies to a user-exit marker from a previous session.
            update_replace.clear_pending_marker(self._pipeline.config.app_data_dir)
            desktop_exit.clear_marker(self._pipeline.config.app_data_dir)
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
        config = self.config
        if config is not None:
            try:
                runtime_endpoint.clear(config.app_data_dir, pid=os.getpid())
            except OSError:
                pass

    def request_exit(self, *, confirm: bool = False) -> dict[str, Any]:
        """Request a local, explicit application shutdown.

        The worker normally stays alive while PlugScribe is idle, so its thread
        is not evidence that work would be interrupted.  Confirmation is only
        required while a recording is actually being imported, transcribed, or
        exported.
        """
        with self._lock:
            status = self._worker_status
        database = self.database
        active_task = None
        if database:
            for task in database.list_tasks(limit=200):
                if task["status"] == "running" or task["stage"] in {"importing", "transcribing", "exporting"}:
                    active_task = task
                    break
        if active_task is not None and not confirm:
            return {
                "accepted": False,
                "requires_confirmation": True,
                "worker_status": status,
                "message": "正在处理录音；确认后才会停止并退出",
                "error": "需要确认中断当前处理",
            }
        # Record the explicit intent before stopping so the native shell ends
        # the whole app instead of treating this exit as a crash to restart.
        config = self.config
        app_data_dir = config.app_data_dir if config is not None else self.config_path.parent
        try:
            desktop_exit.write_marker(app_data_dir, pid=os.getpid())
        except OSError:
            pass  # an unwritable marker must never block an explicit exit
        # Do not wait in the request thread.  The server handler will keep
        # serving this response while a shutdown watcher waits for stop().
        self.stop(timeout=0)
        with self._lock:
            final_status = self._worker_status
        return {
            "accepted": True,
            "requires_confirmation": False,
            "worker_status": final_status,
            "message": "正在退出 PlugScribe" if final_status == "stopping" else "PlugScribe 已停止",
            "error": None,
        }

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
        message = {"scan": "已加入扫描队列", "retry": "已加入重试队列", "retranscribe": "已加入重新转录队列", "title_generate": "正在生成标题", "title_generate_force": "正在重新生成标题", "reload": "设置已保存，正在应用"}.get(
            action_type, "已加入处理队列"
        )
        self._record_action(action_id, action_type, task_id, message)
        self._actions.put({"id": action_id, "type": action_type, "task_id": task_id})
        self._wake.set()
        return {"accepted": True, "action_id": action_id, "task_id": task_id, "message": message, "error": None}

    def preflight(
        self,
        values: dict[str, Any],
        *,
        preserve_existing: bool = False,
        require_transcription_credentials: bool = True,
    ) -> dict[str, Any]:
        if preserve_existing and self.config is not None:
            merged = self.config.to_dict()
            merged.update(values)
            values = merged
        return run_preflight(
            values,
            self.config_path,
            credential_store=self._credential_store,
            require_transcription_credentials=require_transcription_credentials,
        )

    def login_start(self, value: bool) -> dict[str, Any]:
        config = self.config
        result = set_login_start_enabled(value, config_path=self.config_path, app_data_dir=config.app_data_dir if config else None)
        database = self.database
        if database:
            database.set_state("login_start_error", result.get("error") or "")
        return result

    def choose_path(self, kind: str) -> dict[str, Any]:
        if kind not in {"source_dir", "output_dir", "model_path", "minimax_api_key_file", "stt_hub_api_key_file"}:
            return {"accepted": False, "action_id": None, "task_id": None, "message": "选择类型无效", "error": "只允许选择来源目录、输出目录、模型文件或 API Key 文件"}
        is_file = kind in {"model_path", "minimax_api_key_file", "stt_hub_api_key_file"}
        prompt = {
            "source_dir": "选择录音来源目录",
            "output_dir": "选择输出目录",
            "model_path": "选择本地模型文件",
            "minimax_api_key_file": "选择 MiniMax API Key 文件",
            "stt_hub_api_key_file": "选择 stt-hub Token 文件",
        }[kind]
        if os.name == "nt":
            # PowerShell's WinForms picker is native and works without a browser.
            ps = ("Add-Type -AssemblyName System.Windows.Forms; $d=New-Object System.Windows.Forms.OpenFileDialog; "
                  if is_file else "Add-Type -AssemblyName System.Windows.Forms; $d=New-Object System.Windows.Forms.FolderBrowserDialog; ")
            selected_property = "FileName" if is_file else "SelectedPath"
            prompt_property = "Title" if is_file else "Description"
            ps += f'$d.{prompt_property}="{prompt.replace(chr(34), chr(39))}"; if($d.ShowDialog() -eq "OK"){{ $d.{selected_property} }}'
            try:
                result = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, check=False)
            except OSError as error:
                return {"accepted": False, "action_id": None, "task_id": None, "message": "无法打开目录选择器", "error": short_error(error)}
        else:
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

    def save_configuration(
        self,
        values: dict[str, Any],
        *,
        preserve_existing: bool = False,
        require_transcription_credentials: bool = True,
    ) -> dict[str, Any]:
        if preserve_existing and self.config is not None:
            merged = self.config.to_dict()
            merged.update(values)
            values = merged
        elif self.config is not None and not values.get("update_channel") and self.config.update_channel:
            values = {**values, "update_channel": self.config.update_channel}
        raw_sources = values.get("sources")
        if isinstance(raw_sources, (list, tuple)) and raw_sources:
            sources = [Path(str(item)) for item in raw_sources if str(item).strip()]
        elif values.get("source_dir"):
            sources = [Path(str(values["source_dir"]))]
        else:
            sources = []
        legacy_authorization = self.config is not None and self.config.authorized_volumes is None
        authorized = set(self.config.authorized_volumes or ()) if self.config else set()
        missing_identity = False
        for root in sources:
            identity = volume_identity(root)
            if identity:
                authorized.add(identity)
            else:
                missing_identity = True
        # Keeping a legacy config at ``None`` preserves the old
        # "configured source is authorized" behavior when a recorder is
        # unplugged while its settings are saved. The explicit list is
        # written once every configured source can be identified.
        if sources and not (legacy_authorization and missing_identity):
            values = {**values, "authorized_volumes": sorted(authorized)}
        result = self.preflight(
            values,
            preserve_existing=preserve_existing,
            require_transcription_credentials=require_transcription_credentials,
        )
        if not result["ok"]:
            details = [f"{item['label']}：{item['message']}" for item in result["items"] if item["status"] == "error"]
            return {"accepted": False, "action_id": None, "task_id": None,
                    "message": "预检未通过，设置尚未保存",
                    "error": "预检未通过：" + "；".join(details) if details else "请先处理标记为错误的项目",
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
        snapshot["mcp_client"] = self.mcp_client_config()
        return snapshot

    def mcp_client_config(self) -> dict[str, Any]:
        """Return the current install's MCP client command template.

        The template contains paths only, never credentials.  It is shown in
        the settings UI so packaged-app users do not have to guess where the
        bundled Python or MCP executable lives.
        """
        config_path = str(self.config_path)
        if getattr(sys, "frozen", False):
            command = str(Path(sys.executable).with_name("mcp") / "PlugScribeMCP.exe")
            client: dict[str, Any] = {"command": command, "args": ["--config", config_path]}
        else:
            package_root = Path(__file__).resolve().parent.parent
            client = {
                "command": sys.executable,
                "args": ["-m", "plugscribe.mcp_server", "--config", config_path],
                "env": {"PYTHONPATH": str(package_root)},
            }
        return {"mcpServers": {"plugscribe": client}}

    def recordings(self, *, query: str | None = None, status: str | None = None,
                   limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Return the stable recording-library DTO used by the new client."""
        database = self.database
        if database is None:
            return {"items": [], "limit": limit, "offset": offset, "total": 0}
        from .recordings import RecordingService
        return RecordingService(database).list(query=query, status=status, limit=limit, offset=offset)

    def recording(self, recording_id: str) -> dict[str, Any] | None:
        database = self.database
        if database is None:
            return None
        from .recordings import RecordingService
        return RecordingService(database).get(recording_id)

    def search_recordings(self, *, library_id: str, query: str | None = None,
                          date_from: str | None = None, date_to: str | None = None,
                          limit: int = 10, offset: int = 0) -> dict[str, Any]:
        database = self.database
        if database is None:
            return {"library_id": library_id, "query": query, "total": 0, "items": []}
        from .recordings import RecordingService
        return RecordingService(database).search(
            library_id=library_id, query=query, date_from=date_from, date_to=date_to,
            limit=limit, offset=offset,
        )

    def devices(self) -> list[dict[str, Any]]:
        database = self.database
        if database is None:
            return []
        sources = [dict(row) for row in database.list_sources()]
        result: list[dict[str, Any]] = []
        for row in database.list_devices():
            device = dict(row)
            device["connected"] = bool(device.get("connected"))
            device_sources = [item for item in sources if item.get("device_id") == device["id"]]
            if not device_sources:
                continue
            source_root = device_sources[0].get("root_path")
            device["removable"] = volume_is_removable(source_root) if source_root else None
            device["sources"] = device_sources
            source_ids = [str(item["id"]) for item in device_sources if item.get("id")]
            if source_ids:
                placeholders = ",".join("?" for _ in source_ids)
                with database.connection() as connection:
                    batch = connection.execute(
                        f"SELECT * FROM batches WHERE source_id IN ({placeholders}) ORDER BY started_at DESC LIMIT 1",
                        source_ids,
                    ).fetchone()
                if batch:
                    device["batch"] = {**dict(batch), **database.batch_security(str(batch["id"]))}
            result.append(device)
        return result

    def volume_candidates(self) -> dict[str, Any]:
        """Return removable volumes awaiting explicit authorization."""
        pipeline = self._pipeline
        if pipeline is None:
            return {"items": [], "pending": []}
        pending = []
        for root in pipeline.scan_roots():
            status = pipeline.volume_status(root)
            if status["needs_confirmation"]:
                pending.append({**status, "configured": True})
        return {"items": list(pipeline.discover_volume_candidates()), "pending": pending}

    def authorize_volume(self, root: str) -> dict[str, Any]:
        """Authorize one detected or configured volume for automatic scanning."""
        config = self.config
        pipeline = self._pipeline
        if config is None or pipeline is None:
            raise ValueError("请先完成设置")
        target = Path(str(root)).resolve()
        target_key = str(target).casefold()
        configured = {str(Path(item).resolve()).casefold() for item in config.source_dirs}
        status = pipeline.volume_status(target)
        if not status["removable"] or not status["identity"]:
            raise ValueError("无法确认这块设备的身份，请重新插入后再试")
        is_configured = target_key in configured
        candidates = {str(Path(item["root"]).resolve()).casefold()
                      for item in pipeline.discover_volume_candidates()}
        if not is_configured and target_key not in candidates:
            raise ValueError("未发现该可移动设备，请重新插入后再试")
        sources = [str(item) for item in config.source_dirs]
        if not is_configured:
            sources.append(str(target))
        authorized = set(config.authorized_volumes or ())
        # Legacy configs authorize their existing sources implicitly. Record
        # those identities now so adding one device cannot untrust another.
        if config.authorized_volumes is None:
            for item in config.source_dirs:
                identity = volume_identity(item)
                if identity:
                    authorized.add(identity)
        authorized.add(status["identity"])
        values = config.to_dict()
        values.update({
            "source_dir": sources[0],
            "sources": sources,
            "authorized_volumes": sorted(authorized),
        })
        return self.save_configuration(
            values,
            preserve_existing=False,
            require_transcription_credentials=False,
        )

    def public_settings(self) -> dict[str, Any]:
        """Return only UI settings; credentials remain write-only."""
        config = self.config
        if config is None:
            from . import platform_support
            try:
                minimax_configured = bool(self._credential_store.get("minimax"))
                stt_hub_configured = bool(self._credential_store.get("stt-hub"))
            except (OSError, PermissionError, ValueError):
                minimax_configured = stt_hub_configured = False
            source_dir = platform_support.default_source_dir()
            return {
                "configured": False,
                "source_dir": str(source_dir),
                "sources": [str(source_dir)],
                "output_dir": str(platform_support.default_library_dir()),
                "model_path": str(platform_support.default_model_path()),
                "language": "zh",
                "ui_language": "zh-CN",
                "transcription_provider": platform_support.default_provider(),
                "auto_transcribe": True,
                "minimax_endpoint": "https://api.minimaxi.com/v1/speech_to_text",
                "minimax_endpoint_profile": "minimax",
                "minimax_model": "asr-1.0",
                "minimax_api_key_configured": minimax_configured,
                "minimax_credential_source": "keychain" if minimax_configured else "none",
                "stt_hub_api_key_configured": stt_hub_configured,
                "title_credentials_configured": self._title_credentials_configured,
                "login_start": login_start_enabled(),
                "event_hook": EventHookConfig().to_dict(),
                "mcp": McpConfig().to_dict(),
            }
        values = config.to_dict()
        allowed = {
            "source_dir", "sources", "output_dir", "model_path", "language", "ui_language",
            "scan_interval_seconds", "stable_window_seconds", "transcription_provider",
            "auto_transcribe",
            "output_formats", "include_timestamps", "include_speakers",
            "title_enabled", "title_provider", "title_model",
            "minimax_endpoint", "minimax_endpoint_profile", "minimax_model",
            "minimax_chunk_seconds", "minimax_chunking", "minimax_overlap_seconds",
            "skip_silence", "silence_skip_threshold_db", "silence_skip_min_seconds",
            "minimax_silence_threshold_db", "minimax_silence_duration",
            "stt_hub_chunk_seconds", "stt_hub_chunking", "stt_hub_overlap_seconds",
            "stt_hub_silence_threshold_db", "stt_hub_silence_duration",
            "event_hook", "mcp",
        }
        result = {key: values[key] for key in allowed if key in values}
        result["login_start"] = login_start_enabled()
        try:
            keychain_configured = bool(self._credential_store.get("minimax"))
        except (OSError, PermissionError, ValueError):
            keychain_configured = False
        result["minimax_api_key_configured"] = keychain_configured
        result["minimax_credential_source"] = "keychain" if keychain_configured else "none"
        # Show legacy beta.1 file credentials as configured, but never expose
        # their contents; the UI still guides users toward Keychain storage.
        if not result["minimax_api_key_configured"] and config.minimax_api_key_file:
            result["minimax_api_key_configured"] = config.minimax_api_key_file.is_file()
            if result["minimax_api_key_configured"]:
                result["minimax_credential_source"] = "legacy-file"
        try:
            stt_hub_configured = bool(self._credential_store.get("stt-hub"))
        except (OSError, PermissionError, ValueError):
            stt_hub_configured = False
        result["stt_hub_api_key_configured"] = stt_hub_configured or bool(config.stt_hub_api_key_file and config.stt_hub_api_key_file.is_file())
        result["title_credentials_configured"] = self._title_credentials_configured
        return result

    def save_minimax_credentials(self, values: dict[str, Any]) -> dict[str, Any]:
        """Save or clear the official MiniMax API key without touching config.json."""
        action = values.get("action", "set")
        if action == "clear":
            self._credential_store.delete("minimax")
            # Disable (but never delete) a beta.1 key-file reference so a
            # clear action cannot silently keep authenticating with the old
            # file. The file itself remains untouched for user recovery.
            config = self.config
            if config is not None and config.minimax_api_key_file is not None:
                settings = config.to_dict()
                settings["minimax_api_key_file"] = ""
                replacement = Config.from_dict(settings, base_dir=self.config_path.parent)
                atomic_write_json(self.config_path, replacement.to_dict())
                self._activate(replacement)
            return {"accepted": True, "configured": False, "message": "MiniMax API Key 已清除", "error": None}
        api_key = values.get("api_key")
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("MiniMax API Key 不能为空")
        self._credential_store.set("minimax", api_key.strip())
        return {"accepted": True, "configured": True, "message": "MiniMax API Key 已安全保存", "error": None}

    def save_stt_hub_credentials(self, values: dict[str, Any]) -> dict[str, Any]:
        """Save or clear the private stt-hub token without touching its file."""
        if values.get("action", "set") == "clear":
            self._credential_store.delete("stt-hub")
            config = self.config
            if config is not None and config.stt_hub_api_key_file is not None:
                settings = config.to_dict()
                settings["stt_hub_api_key_file"] = ""
                replacement = Config.from_dict(settings, base_dir=self.config_path.parent)
                atomic_write_json(self.config_path, replacement.to_dict())
                self._activate(replacement)
            return {"accepted": True, "configured": False, "message": "stt-hub Token 已清除", "error": None}
        token = values.get("api_key", values.get("token"))
        if not isinstance(token, str) or not token.strip():
            raise ValueError("stt-hub Token 不能为空")
        self._credential_store.set("stt-hub", token.strip())
        return {"accepted": True, "configured": True, "message": "stt-hub Token 已安全保存", "error": None}

    def check_minimax_credentials(self, values: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run a tiny synthetic ASR probe, never reading a user's recording."""
        import io
        import urllib.error
        import urllib.request
        import uuid
        import wave

        values = values or {}
        supplied = values.get("api_key")
        if supplied is not None and (not isinstance(supplied, str) or not supplied.strip()):
            raise ValueError("MiniMax API Key 不能为空")
        key = supplied.strip() if isinstance(supplied, str) else None
        if not key:
            try:
                key = self._credential_store.get("minimax")
            except (OSError, PermissionError, ValueError):
                key = None
        config = self.config
        legacy = config.minimax_api_key_file if config else None
        if not key and legacy and legacy.is_file():
            try:
                key = legacy.read_text(encoding="utf-8").strip()
            except OSError:
                key = None
        if not key:
            return {"available": False, "configured": False, "message": "尚未配置 MiniMax API Key"}
        endpoint = (config.minimax_endpoint if config else "https://api.minimaxi.com/v1/speech_to_text")
        if config and config.minimax_endpoint_profile != "minimax":
            return {"available": False, "configured": True, "message": "当前不是 MiniMax 官方 API，无法在此检测"}
        wav = io.BytesIO()
        with wave.open(wav, "wb") as audio:
            audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(16000)
            audio.writeframes(b"\x00\x00" * 48000)
        boundary = f"----PlugScribeProbe{uuid.uuid4().hex}"
        fields = {"model": config.minimax_model if config else "asr-1.0", "response_format": "verbose_json",
                  "timestamp_level": "sentence", "stream": "false", "language": config.language if config else "zh"}
        body = bytearray()
        for name, value in fields.items():
            body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"plugscribe-probe.wav\"\r\nContent-Type: audio/wav\r\n\r\n".encode())
        body.extend(wav.getvalue()); body.extend(f"\r\n--{boundary}--\r\n".encode())
        request = urllib.request.Request(
            endpoint, data=bytes(body),
            method="POST",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=12) as response:
                # A successful response is unusual for an empty ASR request.
                # Inspect a JSON error envelope when present so a 200-level
                # application error is not mistaken for a valid credential.
                raw = response.read()
                try:
                    payload = __import__("json").loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    return {"available": False, "configured": True, "message": "MiniMax 返回格式异常，测试失败"}
                base = payload.get("base_resp") if isinstance(payload, dict) else None
                if isinstance(base, dict):
                    if int(base.get("status_code", 0) or 0) != 0:
                        return {"available": False, "configured": True, "message": "MiniMax 拒绝测试音频"}
                elif not any(key in payload for key in ("text", "segments", "transcription", "result")):
                    return {"available": False, "configured": True, "message": "MiniMax 返回结果异常，测试失败"}
                return {"available": True, "configured": True, "message": "MiniMax API Key 有效，测试音频识别成功"}
        except urllib.error.HTTPError as error:
            if error.code in {401, 403}:
                return {"available": False, "configured": True, "message": "API Key 无效或无权限"}
            if error.code == 429:
                return {"available": False, "configured": True, "message": "MiniMax 额度或频率受限，无法完成测试"}
            return {"available": False, "configured": True, "message": f"服务暂时不可用（HTTP {error.code}）"}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return {"available": False, "configured": True, "message": "无法连接 MiniMax 服务"}

    def diarization_status(self) -> dict[str, Any]:
        from .diarization import status
        from . import platform_support
        config = self.config
        if not config or not platform_support.is_macos():
            return {"supported": platform_support.is_macos(), "runtime_ready": False, "models_ready": False}
        return {"supported": True, **status(config.app_data_dir, config.ffmpeg)}

    def voiceprint_status(self) -> dict[str, Any]:
        from . import platform_support
        from .voiceprints import Voiceprints
        config = self.config
        supported = bool(config and platform_support.is_macos())
        return {"supported": supported, "profiles": Voiceprints(config.app_data_dir).list() if supported else []}

    def enroll_recording_voiceprint(self, recording_id: str, speaker: str) -> dict[str, Any]:
        import json
        from . import platform_support
        from .voiceprints import Voiceprints
        with self._lock:
            if not self.config or not self.database or not platform_support.is_macos():
                raise ValueError("声纹建档目前支持 macOS")
            task = self.database.task_by_id(recording_id)
            if task is None or task["stage"] != "completed":
                raise ValueError("请先完成录音处理")
            payload = json.loads(Path(task["result_path"]).read_text(encoding="utf-8"))
            if payload.get("processing", {}).get("diarization_engine") != "sherpa-onnx":
                raise ValueError("这条录音尚未完成本机说话人分离，无法建立声纹档案")
            try:
                profile_id = Voiceprints(self.config.app_data_dir).enroll(payload, speaker)
            except FileNotFoundError as error:
                raise ValueError("没有可用声纹，请使用新版本重新处理录音") from error
            return {"accepted": True, "profile_id": profile_id, "message": "已记住声音，新录音会尝试自动认人"}

    def remove_voiceprint(self, profile_id: str) -> dict[str, Any]:
        from .voiceprints import Voiceprints
        if not self.config:
            raise ValueError("请先完成设置")
        Voiceprints(self.config.app_data_dir).remove(profile_id)
        return {"accepted": True, "message": "声纹档案已删除"}

    def install_diarization_models(self) -> dict[str, Any]:
        from .diarization import install_models, runtime_executable
        from . import platform_support
        config = self.config
        if not config or not platform_support.is_macos():
            raise ValueError("请先完成 macOS 应用设置")
        if runtime_executable(config.ffmpeg) is None:
            raise ValueError("当前安装包缺少本机说话人运行时，请安装支持说话人分离的新版本")
        install_models(config.app_data_dir)
        return {"accepted": True, "message": "说话人模型已安装并校验", **self.diarization_status()}

    def local_runtime_status(self) -> dict[str, Any]:
        from . import platform_support
        if not platform_support.supports_local_transcription():
            return {
                "configured": self.config is not None,
                "supported": False,
                "model_ready": False,
                "bundled_tools_ready": False,
                "required_bytes": 0,
            }
        config = self.config
        from .local_runtime import status
        # In a bundled .app Python runs from Contents/Resources/app while the
        # audited executables live beside it in Contents/Resources/local-runtime.
        # Keep the source checkout layout working too.
        module_path = Path(__file__).resolve()
        bundled_resources = module_path.parents[2]
        resources = bundled_resources if (bundled_resources / "local-runtime").is_dir() else module_path.parent
        model_path = config.model_path if config is not None else expand_path("~/Models/ggml-base.bin")
        value = status(model_path, resources)
        return {"configured": config is not None, "model_path": str(value.model_path),
                "model_ready": value.model_ready, "bundled_tools_ready": value.bundled_tools_ready,
                "required_bytes": value.required_bytes}

    def install_local_model(self, requested_path: str | None = None) -> dict[str, Any]:
        from . import platform_support
        if not platform_support.supports_local_transcription():
            raise ValueError("Windows 版不提供本机转录")
        config = self.config
        from .local_runtime import install_model, status
        model_path = config.model_path if config is not None else expand_path("~/Models/ggml-base.bin")
        if requested_path is not None:
            if not isinstance(requested_path, str) or not requested_path.strip():
                raise ValueError("模型路径不能为空")
            model_path = expand_path(requested_path.strip())
            if model_path == Path(model_path.anchor) or model_path.is_dir():
                raise ValueError("模型路径必须是普通文件路径")
        installed = install_model(model_path)
        module_path = Path(__file__).resolve()
        bundled_resources = module_path.parents[2]
        resources = bundled_resources if (bundled_resources / "local-runtime").is_dir() else module_path.parent
        value = status(model_path, resources)
        return {"accepted": True, "message": "本机 Whisper 模型已安装并校验", "configured": config is not None,
                "model_path": str(value.model_path), "model_ready": value.model_ready,
                "bundled_tools_ready": value.bundled_tools_ready, "required_bytes": value.required_bytes}

    def update_status(self, *, force: bool = False) -> dict[str, Any]:
        status = dict(self.update_checker.status(force=force))
        status["channel"] = self.update_channel()
        self._maybe_prefetch_update(status)
        status["download"] = self.update_download_state()
        status["dismissed_announcement"] = self.database.get_state("dismissed_announcement") if self.database else None
        return status

    def update_channel(self) -> str:
        config = self.config
        if config is not None and config.update_channel:
            return config.update_channel
        return channels.infer(release_version())

    def set_update_channel(self, channel: str) -> dict[str, Any]:
        target = channels.validate(channel)
        config = self.config
        if config is None:
            return {"accepted": False, "message": "尚未完成设置，无法切换更新通道"}
        updated = replace(config, update_channel=target)
        atomic_write_json(self.config_path, updated.to_dict())
        with self._lock:
            self._config = updated
        return {"accepted": True, "channel": target}

    def set_ui_language(self, language: str) -> dict[str, Any]:
        if language not in {"zh-CN", "en"}:
            raise ValueError("界面语言必须是 zh-CN 或 en")
        config = self.config
        if config is None:
            return {"accepted": False, "message": "尚未完成设置，无法切换界面语言"}
        if config.ui_language == language:
            return {"accepted": True, "ui_language": language}
        updated = replace(config, ui_language=language)
        atomic_write_json(self.config_path, updated.to_dict())
        with self._lock:
            self._config = updated
            pipeline = self._pipeline
        if pipeline is not None:
            pipeline.config = updated
            setter = getattr(pipeline.exporter, "set_language", None)
            if callable(setter):
                setter(language)
        return {"accepted": True, "ui_language": language}

    def dismiss_announcement(self, announcement_id: str) -> dict[str, Any]:
        if not isinstance(announcement_id, str) or not announcement_id.strip():
            raise ValueError("公告参数无效")
        if self.database is not None:
            self.database.set_state("dismissed_announcement", announcement_id.strip())
        return {"accepted": True, "message": "已关闭公告"}

    def update_download_state(self) -> dict[str, Any]:
        with self._update_lock:
            return dict(self._update_download)

    def _set_update_download(self, **changes: Any) -> None:
        with self._update_lock:
            self._update_download.update(changes)

    @staticmethod
    def _installable(status: dict[str, Any]) -> bool:
        return status.get("state") == "available" and status.get("signature") == "verified"

    def _maybe_prefetch_update(self, status: dict[str, Any]) -> None:
        if not self._installable(status):
            return
        version = str(status.get("latest") or "")
        if not version:
            return
        with self._update_lock:
            if self._update_download.get("version") == version and self._update_download["state"] in {
                "downloading", "ready", "launching", "restarting", "launched",
            }:
                return
            if version in self._update_prefetch_attempted:
                return
            self._update_prefetch_attempted.add(version)
        self._start_update_download(status, launch_after=False)

    def _start_update_download(self, status: dict[str, Any], *, launch_after: bool) -> bool:
        version = str(status.get("latest") or "")
        with self._update_lock:
            state = self._update_download["state"]
            if state in {"downloading", "launching", "restarting"}:
                return False
            if state == "ready" and self._update_download.get("version") == version:
                return False
            self._update_download = {
                "state": "downloading",
                "received": 0,
                "total": int(status.get("size") or 0),
                "version": version,
                "feed": status.get("feed"),
                "error": None,
                "path": None,
            }
        entry = {key: status.get(key) for key in ("filename", "download_url", "size", "sha256")}
        entry.update({"version": version, "feed": status.get("feed")})
        threading.Thread(
            target=self._run_update_download,
            args=(entry, launch_after),
            name="plugscribe-update-install",
            daemon=True,
        ).start()
        return True

    def update_prepare(self, *, force: bool = False) -> dict[str, Any]:
        status = self.update_checker.status(force=force)
        if not self._installable(status):
            return {"accepted": False, "message": "当前没有可下载的新版本"}
        with self._update_lock:
            if self._update_download["state"] == "ready" and self._update_download.get("version") == status.get("latest"):
                return {"accepted": True, "message": "安装包已下载并校验"}
        if not self._start_update_download(status, launch_after=False):
            return {"accepted": True, "message": "更新正在处理中"}
        return {"accepted": True, "message": "已开始下载更新安装包"}

    def update_install(self, *, force: bool = False) -> dict[str, Any]:
        status = self.update_checker.status(force=force)
        if not self._installable(status):
            return {"accepted": False, "message": "当前没有可安装的新版本"}
        if self._has_active_work():
            return {"accepted": False, "message": "正在处理录音，完成后再更新"}
        with self._update_lock:
            prepared = self._update_download["state"] == "ready" and self._update_download.get("version") == status.get("latest")
        if prepared:
            return self._launch_prepared_update(status)
        if not self._start_update_download(status, launch_after=True):
            return {"accepted": False, "message": "更新正在处理中"}
        return {"accepted": True, "message": "已开始下载更新"}

    def update_launch(self) -> dict[str, Any]:
        status = self.update_checker.status(force=False)
        if not self._installable(status):
            return {"accepted": False, "message": "当前没有可安装的新版本"}
        if self._has_active_work():
            return {"accepted": False, "message": "正在处理录音，完成后再更新"}
        with self._update_lock:
            download = dict(self._update_download)
        if download["state"] != "ready" or download.get("version") != status.get("latest"):
            return {"accepted": False, "message": "安装包尚未下载完成"}
        return self._launch_prepared_update(status)

    def _launch_prepared_update(self, status: dict[str, Any]) -> dict[str, Any]:
        config = self.config
        if config is None:
            return {"accepted": False, "message": "尚未完成设置，无法启动更新"}
        with self._update_lock:
            download = dict(self._update_download)
        filename = status.get("filename")
        path = Path(str(download.get("path") or ""))
        expected = config.app_data_dir / "updates" / str(filename or "")
        if (
            download["state"] != "ready"
            or not filename
            or path.resolve() != expected.resolve()
            or not path.is_file()
            or (status.get("size") and path.stat().st_size != int(status["size"]))
        ):
            self._set_update_download(state="failed", error="安装包缺失或校验状态已失效，请重新下载")
            return {"accepted": False, "message": "安装包缺失或校验状态已失效，请重新下载"}
        self._set_update_download(state="launching")
        return {
            "accepted": self._launch_downloaded(path, {
                "feed": status.get("feed"),
                "version": status.get("latest") or status.get("version"),
            }),
            "message": "正在启动安装程序",
        }

    def _has_active_work(self) -> bool:
        database = self.database
        if database is None:
            return False
        for task in database.list_tasks(limit=200):
            if task["status"] == "running" or task["stage"] in {"importing", "transcribing", "exporting"}:
                return True
        return False

    def _run_update_download(self, entry: dict[str, Any], launch_after: bool) -> None:
        config = self.config
        if config is None:
            self._set_update_download(state="failed", error="尚未完成设置，无法下载更新")
            return

        def progress(received: int, total: int) -> None:
            self._set_update_download(received=received, total=total)

        try:
            path = self._update_downloader(entry, config.app_data_dir / "updates", on_progress=progress)
        except InstallError as error:
            self._set_update_download(state="failed", error=short_error(error))
            return
        self._set_update_download(path=str(path), received=path.stat().st_size, total=path.stat().st_size)
        if not launch_after:
            self._set_update_download(state="ready")
            return
        self._set_update_download(state="launching")
        self._launch_downloaded(path, {
            "feed": entry.get("feed"),
            "version": entry.get("version"),
        })

    def _launch_downloaded(self, path: Path, status: dict[str, Any]) -> bool:
        # Every platform hands the verified installer to the operating system.
        # In-place bundle swapping stays out of the update path until the app
        # is signed and notarized; silently restarting an unsigned bundle is
        # exactly what Gatekeeper/SmartScreen is designed to stop.
        feed = str(status.get("feed") or "")
        version = str(status.get("version") or status.get("latest") or "")
        if feed == "stable" and version and self.update_channel() != "stable":
            self._write_pending_channel(version, "stable")

        try:
            launch_installer(path, launcher=self._opener)
        except (InstallError, OSError) as error:
            self._set_update_download(state="failed", error=short_error(error))
            return False
        self._set_update_download(state="launched")
        return True

    def _pending_channel_path(self) -> Path | None:
        config = self.config
        if config is None:
            return None
        return config.app_data_dir / "updates" / "pending-channel.json"

    def _write_pending_channel(self, version: str, channel: str) -> None:
        path = self._pending_channel_path()
        if path is None:
            return
        atomic_write_json(path, {"version": version, "target_channel": channels.validate(channel)})

    def _clear_pending_channel(self) -> None:
        path = self._pending_channel_path()
        if path is not None:
            path.unlink(missing_ok=True)

    def _apply_pending_channel(self) -> None:
        """Promote a beta client to stable after the installed version lands."""
        path = self._pending_channel_path()
        config = self.config
        if path is None or config is None or not path.is_file():
            return
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self._clear_pending_channel()
            return
        if not isinstance(value, dict) or value.get("version") != release_version():
            # The installer was cancelled or a different build was installed.
            self._clear_pending_channel()
            return
        try:
            target = channels.validate(str(value.get("target_channel") or ""))
        except channels.ChannelError:
            self._clear_pending_channel()
            return
        if target != config.update_channel:
            updated = replace(config, update_channel=target)
            atomic_write_json(self.config_path, updated.to_dict())
            with self._lock:
                self._config = updated
        self._clear_pending_channel()

    def runtime(self) -> dict[str, Any]:
        from . import platform_support
        database = self.database
        config = self.config
        latest = dict(database.latest_batch()) if database and database.latest_batch() else None
        security = database.batch_security(str(latest["id"])) if database and latest else None
        with self._lock:
            worker = {"status": self._worker_status, "error": self._worker_error}
        active_task = None
        if database:
            for task in database.list_tasks(limit=200):
                if task["status"] == "running" or task["stage"] in {"importing", "transcribing", "exporting"}:
                    active_task = {"id": task["id"], "filename": task["original_filename"], "stage": task["stage"]}
                    break
        worker["active"] = active_task is not None
        worker["active_task"] = active_task
        return {
            "configured": self.configured,
            "library_id": database.get_state("library_id") if database else None,
            "mcp_client": self.mcp_client_config(),
            "platform": platform_support.platform_info(),
            "release_version": release_version(),
            "worker": worker,
            "devices": self.devices(),
            "batch": ({**latest, **security} if latest and security else latest),
            "scan": {
                "last_at": database.get_state("last_scan_at") if database else None,
                "last_message": database.get_state("last_scan_message") if database else None,
            },
            "output_dir": str(config.output_dir) if config else None,
            "transcription": {
                "provider": config.transcription_provider if config else platform_support.default_provider(),
                "label": (
                    "本机 Whisper"
                    if config and config.transcription_provider == "local"
                    else ("STT Hub" if config and config.minimax_endpoint_profile == "stt-hub" else "MiniMax")
                ),
                "available": bool(config and ((config.model_path.is_file()) if config.transcription_provider == "local" else True)),
                "supports_speakers": bool(config and config.transcription_provider == "minimax"),
                "consumes_api_budget": bool(
                    config
                    and config.transcription_provider == "minimax"
                    and config.minimax_endpoint_profile != "stt-hub"
                ),
            },
            "auto_transcribe": bool(config.auto_transcribe) if config else True,
            "update": self.update_status(),
        }

    def save_title_provider(self, values: dict[str, Any]) -> dict[str, Any]:
        config = self.config
        if config is None:
            raise ValueError("请先完成设置")
        enabled = values.get("enabled", config.title_enabled)
        if not isinstance(enabled, bool):
            raise ValueError("标题开关参数无效")
        provider = str(values.get("provider") or config.title_provider).strip().lower()
        model = str(values.get("model") or config.title_model).strip()
        if provider != "deepseek" or not model:
            raise ValueError("标题服务配置无效")
        api_key = values.get("api_key")
        if api_key is not None:
            if not isinstance(api_key, str) or not api_key.strip():
                raise ValueError("API Key 不能为空")
            self._credential_store.set("deepseek", api_key.strip())
            self._title_credentials_configured = True
        settings = config.to_dict()
        settings.update({"title_enabled": enabled, "title_provider": provider, "title_model": model})
        result = self.save_configuration(settings)
        result["configured"] = self._title_credentials_configured
        return result

    def check_title_provider(self, values: dict[str, Any]) -> dict[str, Any]:
        import json
        import urllib.error
        import urllib.request

        api_key = values.get("api_key")
        if api_key is not None and (not isinstance(api_key, str) or not api_key.strip()):
            raise ValueError("API Key 不能为空")
        key = api_key.strip() if isinstance(api_key, str) else self._credential_store.get("deepseek")
        if not key:
            return {"available": False, "configured": False, "message": "尚未配置 API Key"}
        request = urllib.request.Request(
            "https://api.deepseek.com/models",
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=12) as response:
                payload = json.loads(response.read())
            available = isinstance(payload, dict) and isinstance(payload.get("data"), list)
            return {"available": available, "configured": True, "message": "连接正常" if available else "服务返回异常"}
        except urllib.error.HTTPError as error:
            message = "API Key 无效" if error.code in {401, 403} else f"服务暂时不可用（HTTP {error.code}）"
            return {"available": False, "configured": not bool(api_key), "message": message}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return {"available": False, "configured": not bool(api_key), "message": "无法连接标题服务"}

    def set_manual_title(self, recording_id: str, title: str) -> dict[str, Any]:
        database = self.database
        if database is None:
            raise ValueError("请先完成设置")
        from .titles import TitleService
        return TitleService(database).set_manual_title(recording_id, title)

    def edit_recording_speaker(self, recording_id: str, values: dict[str, Any]) -> dict[str, Any]:
        import json
        from .speakers import edit_speaker
        from .util import file_hash
        with self._lock:
            pipeline = self._pipeline
            if pipeline is None:
                raise ValueError("请先完成设置")
            task = pipeline.db.task_by_id(recording_id)
            if task is None:
                raise ValueError("找不到录音")
            if task["stage"] != "completed" or task["status"] != "succeeded":
                raise ValueError("请等待录音处理完成后再修改说话人")
            path = Path(task["result_path"])
            payload = json.loads(path.read_text(encoding="utf-8"))
            updated = edit_speaker(payload, values.get("speaker"), name=values.get("name"), target=values.get("target"))
            atomic_write_json(path, updated)
            pipeline.db.update_task(recording_id, result_hash=file_hash(path))
            try:
                from .export import Exporter
                # Update every existing format, even if current settings changed.
                formats = {kind for kind in ("markdown", "txt", "srt") if task[f"{kind}_path"]}
                exporter = Exporter(pipeline.config.output_dir, formats=formats or {"markdown"},
                                    include_timestamps=pipeline.config.include_timestamps,
                                    include_speakers=True,
                                    language=pipeline.config.ui_language,
                                    library_id=pipeline.db.get_state("library_id"))
                exported = exporter.rewrite(task, updated)
                pipeline.db.update_task(recording_id, **exported)
            except (OSError, RuntimeError, ValueError) as error:
                pipeline.db.update_task(recording_id, stage="failed", status="failed", failed_stage="export",
                                        last_error="说话人修改已保存，导出失败，请重试")
                raise ValueError("说话人修改已保存，导出失败，请在录音详情重试") from error
            return {"accepted": True, "message": "整份稿件的说话人已更新"}

    def request_title(self, recording_id: str, *, force: bool = False) -> dict[str, Any]:
        if self.recording(recording_id) is None:
            raise KeyError("找不到录音")
        return self.enqueue("title_generate_force" if force else "title_generate", task_id=recording_id)

    def _run_multi_source_scan(self, pipeline: Pipeline) -> dict[str, Any]:
        """Scan each configured source in its own import batch.

        This path is used only when the new ``sources`` configuration has
        more than one root.  The single-source path below remains unchanged
        for existing installs and notification behavior.
        """
        database = pipeline.db
        aggregate: dict[str, Any] = {"source_available": False, "files_seen": 0, "actions": [], "batches": []}
        imported_task_ids: list[str] = []
        for root in pipeline.scan_roots():
            batch_id = uuid.uuid4().hex
            started_at = now_iso()
            database.create_batch(batch_id, started_at)
            try:
                result = pipeline.scan_once(process=False, source_root=root)
            except Exception as error:
                result = {"source_available": False, "files_seen": 0, "actions": [], "message": short_error(error)}
            actions = result.get("actions") or []
            waiting = sum(1 for item in actions if item.get("action") == "waiting_stable")
            duplicates = sum(1 for item in actions if item.get("action") == "duplicate")
            imported = sum(1 for item in actions if item.get("action") in {"processed", "retried", "reimported"})
            failed = sum(1 for item in actions if item.get("action") == "failed")
            finished_at = now_iso()
            source_row = database.source_by_root(str(root.resolve()))
            source_id = next((item.get("source_id") for item in actions if item.get("source_id")), source_row["id"] if source_row else None)
            database.finish_batch(batch_id, source_id=source_id,
                                  finished_import_at=finished_at, source_available=1 if result.get("source_available") else 0,
                                  files_seen=int(result.get("files_seen") or 0), new_recordings=imported,
                                  duplicates=duplicates, waiting_stable=waiting, import_failed=failed)
            status_map = {"processed": "verified", "retried": "verified", "reimported": "verified", "duplicate": "duplicate_with_verified_object",
                          "waiting_stable": "waiting", "failed": "failed"}
            for item in actions:
                task_id = item.get("task_id")
                task = database.task_by_id(str(task_id)) if task_id else None
                database.add_batch_item(batch_id, task_id=str(task_id) if task_id else None,
                                        source_path=str(item.get("path") or ""),
                                        status=status_map.get(str(item.get("action")), str(item.get("action") or "unknown")),
                                        content_hash=task["content_hash"] if task else None,
                                        verified_at=finished_at if item.get("action") in {"processed", "retried", "reimported", "duplicate"} else None,
                                        last_error=item.get("error"))
                if item.get("action") in {"processed", "retried", "reimported"} and task_id:
                    imported_task_ids.append(str(task_id))
            security = database.batch_security(batch_id)
            if security["all_supported_recordings_secured"]:
                database.finish_batch(batch_id, verified_at=finished_at)
            aggregate["source_available"] = aggregate["source_available"] or bool(result.get("source_available"))
            aggregate["files_seen"] += int(result.get("files_seen") or 0)
            aggregate["actions"].extend(actions)
            aggregate["batches"].append({"batch_id": batch_id, "source_id": security.get("source_id"), **security})
        if pipeline.config.auto_transcribe:
            process_ids = [*imported_task_ids, *self._pending_imported_task_ids(database)]
            for task_id in dict.fromkeys(process_ids):
                pipeline.process_task(task_id)
                self._queue_task_notification(database, task_id)
        self._dispatch_notifications(database)
        aggregate["batch_id"] = aggregate["batches"][-1]["batch_id"] if aggregate["batches"] else None
        return aggregate

    def _run_scan(self) -> dict[str, Any]:
        pipeline = self._pipeline
        if pipeline is None:
            return {"source_available": False, "files_seen": 0, "actions": [], "message": "请先完成设置"}
        scan_roots = pipeline.scan_roots()
        if len(scan_roots) > 1:
            return self._run_multi_source_scan(pipeline)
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
        source_root = scan_roots[0] if scan_roots else pipeline.config.source_dir
        source_row = database.source_by_root(str(source_root.resolve()))
        database.finish_batch(
            batch_id,
            source_id=str(source_row["id"]) if source_row else None,
            finished_import_at=finished_at,
            source_available=1 if result.get("source_available") else 0,
            files_seen=int(result.get("files_seen") or 0),
            new_recordings=imported,
            duplicates=duplicates,
            waiting_stable=waiting,
            import_failed=import_failed,
        )
        status_map = {
            "processed": "verified", "retried": "verified", "reimported": "verified",
            "duplicate": "duplicate_with_verified_object",
            "waiting_stable": "waiting", "failed": "failed",
        }
        for action in actions:
            task_id = action.get("task_id")
            task = database.task_by_id(str(task_id)) if task_id else None
            database.add_batch_item(
                batch_id,
                task_id=str(task_id) if task_id else None,
                source_path=str(action.get("path") or ""),
                status=status_map.get(str(action.get("action")), str(action.get("action") or "unknown")),
                content_hash=task["content_hash"] if task else None,
                verified_at=finished_at if action.get("action") in {"processed", "retried", "reimported", "duplicate"} else None,
                last_error=action.get("error"),
            )
        security = database.batch_security(batch_id)
        if security["all_supported_recordings_secured"]:
            database.finish_batch(batch_id, verified_at=finished_at)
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
        # begin the potentially long-running transcription work.  Pausing
        # auto-transcription leaves verified imports in the queue.
        if pipeline.config.auto_transcribe:
            process_ids = [*imported_task_ids, *self._pending_imported_task_ids(database)]
            for task_id in dict.fromkeys(process_ids):
                pipeline.process_task(task_id)
                self._queue_task_notification(database, task_id)
                self._dispatch_notifications(database)
        return {**result, "batch_id": batch_id}

    @staticmethod
    def _pending_imported_task_ids(database: Any) -> list[str]:
        return [
            str(task["id"])
            for task in database.list_tasks(limit=200)
            if task["stage"] == "imported" and task["status"] in {"succeeded", "waiting"}
        ]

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

    def _raise_if_task_failed(self, pipeline: Pipeline, task_ids: list[str], action_label: str) -> None:
        """Make the queue action reflect a task failure instead of false success."""
        for task_id in task_ids:
            task = pipeline.db.task_by_id(task_id)
            if task is not None and task["status"] == "failed":
                raise RuntimeError(task["last_error"] or f"{action_label}失败")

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
        check = run_preflight(config.to_dict(), self.config_path, credential_store=self._credential_store)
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
                self._raise_if_task_failed(pipeline, ids, "重试")
                self._finish_action(action_id, message=f"已处理重试任务：{len(ids)} 个")
            elif action["type"] == "retranscribe":
                pipeline = self._pipeline
                if pipeline is None:
                    raise ValueError("请先完成设置")
                ids = pipeline.retranscribe(action.get("task_id"))
                for task_id in ids:
                    self._queue_task_notification(pipeline.db, task_id)
                self._dispatch_notifications(pipeline.db)
                self._raise_if_task_failed(pipeline, ids, "重新转录")
                self._finish_action(action_id, message=f"已完成重新转录：{len(ids)} 个")
            elif action["type"] in {"title_generate", "title_generate_force"}:
                pipeline = self._pipeline
                if pipeline is None or pipeline.title_service is None:
                    raise ValueError("标题服务未启用")
                result = pipeline.title_service.generate_for_task(
                    str(action.get("task_id") or ""),
                    force=action["type"] == "title_generate_force",
                )
                if result.get("status") == "failed":
                    raise RuntimeError(result.get("error") or "标题生成失败")
                self._finish_action(action_id, message="标题已生成")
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


def run_app(config_path: str | Path, *, host: str = "127.0.0.1", port: int = 8765,
            open_browser: bool = False, auth_token: str | None = None) -> None:
    from .ui import create_server
    import webbrowser
    import signal

    service = AppService(config_path)
    server = create_server(service, host=host, port=port, token=auth_token)
    service.set_dashboard_url(f"http://{host}:{server.server_port}/")
    service.start()

    url = f"http://{host}:{server.server_port}/"
    print(f"PlugScribe 应用：{url}")
    print("浏览器关闭不会停止后台处理；按 Ctrl-C 退出应用。")
    if open_browser:
        threading.Timer(0.2, lambda: webbrowser.open(url)).start()
    # The native AppKit shell terminates this child on explicit quit. Convert
    # SIGTERM into the same orderly service/server shutdown path instead of
    # allowing the interpreter to disappear mid-copy without cleanup.
    def handle_term(signum, frame):
        del signum, frame
        threading.Thread(target=server.shutdown, name="plugscribe-server-shutdown", daemon=True).start()
        service.stop(timeout=5)
    signal.signal(signal.SIGTERM, handle_term)
    try:
        server.serve_forever()
    finally:
        server.shutdown()
        server.server_close()
        service.stop()
