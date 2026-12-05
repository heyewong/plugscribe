from __future__ import annotations

import http.client
import re
import sqlite3
import tempfile
import time
import unittest
from threading import Event
from unittest.mock import patch
from pathlib import Path

from plugscribe.app import AppService
from plugscribe.config import Config
from plugscribe.credentials import MemoryCredentialStore
from plugscribe.pipeline import Pipeline
from plugscribe.preflight import run_preflight
from plugscribe import platform_support


# CI shares a busy desktop with the developer; wait for the observed state
# instead of assuming a fixed wall-clock budget for worker scheduling.
WAIT_TIMEOUT = 30.0


class FakeTranscriber:
    def transcribe(self, audio_path, *, task_id, content_hash, source_filename):
        return {
            "schema_version": 1,
            "task_id": task_id,
            "content_hash": content_hash,
            "source_filename": source_filename,
            "text": "M2 测试完成",
            "segments": [{"start": 0, "end": 1, "text": "M2 测试完成"}],
            "processing": {"engine": "fake", "model": "test", "language": "zh"},
        }


class M2Tests(unittest.TestCase):
    def setUp(self):
        credentials = patch("plugscribe.credentials.default_credential_store", return_value=MemoryCredentialStore())
        credentials.start()
        self.addCleanup(credentials.stop)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.source = self.root / "source"
        self.output = self.root / "output"
        self.app_data = self.root / "app-data"
        self.source.mkdir()
        self.model = self.root / "model.bin"
        self.model.write_bytes(b"model")
        self.ffmpeg = self.root / "ffmpeg"
        self.whisper = self.root / "whisper-cli"
        self.ffprobe = self.root / ("ffprobe.exe" if platform_support.is_windows() else "ffprobe")
        for executable in (self.ffmpeg, self.whisper, self.ffprobe):
            executable.write_text("#!/bin/sh\n", encoding="utf-8")
            executable.chmod(0o755)
        self.minimax_key = self.root / "minimax.key"
        self.minimax_key.write_text("test-key", encoding="utf-8")

    def config(self) -> Config:
        remote_only = platform_support.is_windows()
        return Config(
            source_dir=self.source,
            output_dir=self.output,
            app_data_dir=self.app_data,
            model_path=self.model,
            whisper_cli=str(self.whisper),
            ffmpeg=str(self.ffmpeg),
            stable_window_seconds=0,
            retry_backoff_seconds=0,
            scan_interval_seconds=60,
            transcription_provider="minimax" if remote_only else "local",
            minimax_api_key_file=self.minimax_key if remote_only else None,
        )

    def values(self, *, source: Path | None = None, output: Path | None = None) -> dict[str, object]:
        config = self.config()
        return {
            "source_dir": str(source or config.source_dir), "output_dir": str(output or config.output_dir),
            "app_data_dir": str(config.app_data_dir), "model_path": str(config.model_path),
            "whisper_cli": config.whisper_cli, "ffmpeg": config.ffmpeg, "language": "zh",
            "scan_interval_seconds": 60, "stable_window_seconds": 0, "retry_backoff_seconds": 0, "threads": 1,
            "transcription_provider": config.transcription_provider,
            "minimax_api_key_file": str(config.minimax_api_key_file) if config.minimax_api_key_file else "",
        }

    def test_preflight_allows_unplugged_device_and_rejects_directory_containment(self):
        missing_source = self.root / "not-mounted"
        result = run_preflight(self.values(source=missing_source), self.root / "config.json")
        self.assertTrue(result["ok"])
        self.assertEqual(next(item for item in result["items"] if item["key"] == "source")["status"], "warning")

        dangerous = run_preflight(self.values(output=self.source / "results"), self.root / "config.json")
        self.assertFalse(dangerous["ok"])
        self.assertEqual(next(item for item in dangerous["items"] if item["key"] == "path_boundary")["status"], "error")

        source_file = self.root / "source-file"
        source_file.write_bytes(b"not a directory")
        invalid_source = run_preflight(self.values(source=source_file), self.root / "config.json")
        self.assertFalse(invalid_source["ok"])
        self.assertEqual(next(item for item in invalid_source["items"] if item["key"] == "source")["status"], "error")

    def test_existing_m1_tasks_table_is_forward_migrated(self):
        path = self.root / "legacy.sqlite3"
        connection = sqlite3.connect(path)
        connection.execute("""CREATE TABLE tasks (
            id TEXT PRIMARY KEY, content_hash TEXT NOT NULL UNIQUE, original_filename TEXT NOT NULL,
            source_path TEXT NOT NULL, source_device_id TEXT, source_size INTEGER NOT NULL,
            source_mtime_ns INTEGER NOT NULL, source_mtime TEXT NOT NULL, discovered_at TEXT NOT NULL,
            imported_at TEXT, imported_path TEXT, output_dir TEXT, stage TEXT NOT NULL, status TEXT NOT NULL,
            failed_stage TEXT, last_error TEXT, retry_count INTEGER NOT NULL DEFAULT 0, next_retry_at REAL,
            result_path TEXT, result_hash TEXT, transcript_path TEXT, transcript_hash TEXT,
            markdown_path TEXT, markdown_hash TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        connection.commit()
        connection.close()
        from plugscribe.db import Database

        database = Database(path)
        with database.connection() as check_connection:
            columns = {row[1] for row in check_connection.execute("PRAGMA table_info(tasks)")}
        self.assertTrue({"started_at", "completed_at", "duration_seconds"}.issubset(columns))

    def test_settings_save_is_atomic_and_starts_worker_on_first_launch(self):
        config_path = self.root / "config.json"
        service = AppService(config_path, pipeline_factory=lambda c: Pipeline(c, transcriber=FakeTranscriber()), notifier=lambda *args: None)
        try:
            result = service.save_configuration(self.values())
            self.assertTrue(result["accepted"], result)
            self.assertEqual(service.config.to_dict(), Config.load(config_path).to_dict())
            self.assertEqual(service.worker_start_count, 1)
        finally:
            service.stop()

    def test_settings_save_reports_the_failing_preflight_item(self):
        config_path = self.root / "config.json"
        service = AppService(config_path, pipeline_factory=lambda c: Pipeline(c, transcriber=FakeTranscriber()), notifier=lambda *args: None)
        result = service.save_configuration(self.values(output=self.source / "results"))
        self.assertFalse(result["accepted"])
        self.assertIn("目录边界", result["error"])
        self.assertIn("来源目录不能包含输出目录", result["error"])
        self.assertFalse(config_path.exists())

    def test_single_worker_lifecycle_and_batch_notification_are_idempotent(self):
        (self.source / "memo.mp3").write_bytes(b"recording")
        notifications: list[tuple[str, str, str | None]] = []
        service = AppService(self.root / "config.json", initial_config=self.config(),
                             pipeline_factory=lambda c: Pipeline(c, transcriber=FakeTranscriber()),
                             notifier=lambda *args: notifications.append(args))
        service.start()
        self.addCleanup(service.stop)
        # This checks completion and idempotence, not disk or runner latency.
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and service.snapshot()["summary"]["completed"] < 1:
            time.sleep(0.03)
        self.assertEqual(service.snapshot()["summary"]["completed"], 1)
        service.start()
        self.assertEqual(service.worker_start_count, 1)
        service.stop()
        first_notifications = len(notifications)
        service.start()
        time.sleep(0.15)
        service.stop()
        self.assertEqual(len(notifications), first_notifications)
        self.assertGreaterEqual(first_notifications, 2)  # batch imported + transcript complete

    def test_batch_notification_precedes_transcription_and_survives_disconnect(self):
        (self.source / "long-memo.mp3").write_bytes(b"recording")
        transcription_started = Event()
        release_transcription = Event()
        notifications: list[tuple[str, str, str | None]] = []

        class BlockedTranscriber(FakeTranscriber):
            def transcribe(self, audio_path, *, task_id, content_hash, source_filename):
                transcription_started.set()
                release_transcription.wait(WAIT_TIMEOUT)
                return super().transcribe(audio_path, task_id=task_id, content_hash=content_hash, source_filename=source_filename)

        service = AppService(self.root / "config.json", initial_config=self.config(),
                             pipeline_factory=lambda c: Pipeline(c, transcriber=BlockedTranscriber()),
                             notifier=lambda *args: notifications.append(args))
        service.start()
        try:
            deadline = time.time() + WAIT_TIMEOUT
            while time.time() < deadline and not (transcription_started.is_set() and notifications):
                time.sleep(0.03)
            self.assertTrue(transcription_started.is_set())
            self.assertTrue(any("弹出设备" in body for _, body, _ in notifications))
            self.assertTrue(service.snapshot()["batch"]["safe_eject"])

            disconnected_source = self.root / "source-disconnected"
            self.source.rename(disconnected_source)
            release_transcription.set()
            deadline = time.time() + WAIT_TIMEOUT
            while time.time() < deadline and service.snapshot()["summary"]["completed"] < 1:
                time.sleep(0.03)
            self.assertEqual(service.snapshot()["summary"]["completed"], 1)
        finally:
            release_transcription.set()
            service.stop()

    def test_restart_recovers_imported_copy_before_transcription(self):
        (self.source / "pending.mp3").write_bytes(b"recording")
        pipeline = Pipeline(self.config(), transcriber=FakeTranscriber())

        result = pipeline.scan_once(process=False)
        self.assertEqual(result["actions"][0]["action"], "processed")
        pending = pipeline.db.list_tasks()[0]
        self.assertEqual(pending["stage"], "imported")
        self.assertEqual(pending["status"], "succeeded")

        pipeline.recover()

        recovered = pipeline.db.task_by_id(pending["id"])
        self.assertEqual(recovered["stage"], "completed")

    def test_graceful_stop_leaves_transcription_recoverable(self):
        (self.source / "interrupted.mp3").write_bytes(b"recording")
        transcription_started = Event()

        class StopAwareTranscriber(FakeTranscriber):
            def transcribe(self, audio_path, *, task_id, content_hash, source_filename):
                transcription_started.set()
                while not service._stop.is_set():
                    time.sleep(0.01)
                raise RuntimeError("模拟退出")

        service = AppService(self.root / "config.json", initial_config=self.config(),
                             pipeline_factory=lambda c: Pipeline(c, transcriber=StopAwareTranscriber()),
                             notifier=lambda *args: None)
        service.start()
        deadline = time.time() + WAIT_TIMEOUT
        while time.time() < deadline and not transcription_started.is_set():
            time.sleep(0.03)
        self.assertTrue(transcription_started.is_set())
        service.stop(timeout=WAIT_TIMEOUT)

        interrupted = next(task for task in service.database.list_tasks() if task["original_filename"] == "interrupted.mp3")
        self.assertEqual(interrupted["stage"], "imported")
        self.assertEqual(interrupted["status"], "succeeded")
        self.assertTrue(Path(interrupted["imported_path"]).is_file())

        recovered = AppService(self.root / "config.json", initial_config=self.config(),
                                pipeline_factory=lambda c: Pipeline(c, transcriber=FakeTranscriber()),
                                notifier=lambda *args: None)
        recovered.start()
        try:
            deadline = time.time() + WAIT_TIMEOUT
            while time.time() < deadline and recovered.snapshot()["summary"]["completed"] < 1:
                time.sleep(0.03)
            self.assertEqual(recovered.snapshot()["summary"]["completed"], 1)
        finally:
            recovered.stop()

    def test_app_restart_recovery_delivers_completion_notification(self):
        (self.source / "pending-notification.mp3").write_bytes(b"recording")
        pipeline = Pipeline(self.config(), transcriber=FakeTranscriber())
        pipeline.scan_once(process=False)
        notifications: list[tuple[str, str, str | None]] = []
        service = AppService(self.root / "config.json", initial_config=self.config(),
                             pipeline_factory=lambda c: Pipeline(c, transcriber=FakeTranscriber()),
                             notifier=lambda *args: notifications.append(args))
        service.start()
        try:
            deadline = time.time() + WAIT_TIMEOUT
            while time.time() < deadline and not any("转录完成" in title for title, _, _ in notifications):
                time.sleep(0.03)
            self.assertTrue(any("转录完成" in title for title, _, _ in notifications))
        finally:
            service.stop()

    def test_import_failure_batch_does_not_emit_safe_eject_notification(self):
        (self.source / "disconnect-during-copy.mp3").write_bytes(b"recording")
        notifications: list[tuple[str, str, str | None]] = []

        def interrupted_copy(source, destination, expected_hash):
            raise IOError("录音笔在复制完成前断开")

        service = AppService(self.root / "config.json", initial_config=self.config(),
                             pipeline_factory=lambda c: Pipeline(c, transcriber=FakeTranscriber(), copy_func=interrupted_copy),
                             notifier=lambda *args: notifications.append(args))
        service.start()
        deadline = time.time() + WAIT_TIMEOUT
        snapshot = service.snapshot()
        while time.time() < deadline and (
            snapshot["summary"]["failed"] < 1 or snapshot["batch"]["import_failed"] < 1
        ):
            time.sleep(0.03)
            snapshot = service.snapshot()
        self.assertEqual(snapshot["summary"]["failed"], 1)
        self.assertEqual(snapshot["batch"]["import_failed"], 1)
        self.assertIn("重新插入后会自动重试", snapshot["tasks"][0]["last_error"])
        self.assertFalse(any("弹出设备" in body for _, body, _ in notifications))
        self.assertFalse(snapshot["batch"]["safe_eject"])
        service.stop()

    def test_import_retry_failure_is_counted_and_does_not_emit_safe_eject_notification(self):
        (self.source / "disconnect-on-retry.mp3").write_bytes(b"recording")
        notifications: list[tuple[str, str, str | None]] = []

        def interrupted_copy(source, destination, expected_hash):
            raise IOError("录音笔在重试复制时断开")

        service = AppService(self.root / "config.json", initial_config=self.config(),
                             pipeline_factory=lambda c: Pipeline(c, transcriber=FakeTranscriber(), copy_func=interrupted_copy),
                             notifier=lambda *args: notifications.append(args))
        try:
            first = service._run_scan()
            self.assertEqual(first["actions"][0]["action"], "failed")
            second = service._run_scan()
            self.assertEqual(second["actions"][0]["action"], "failed")
            self.assertEqual(service.snapshot()["batch"]["import_failed"], 1)
            self.assertFalse(service.snapshot()["batch"]["safe_eject"])
            self.assertFalse(any("弹出设备" in body for _, body, _ in notifications))
        finally:
            service.stop()

    def test_notification_failure_leaves_outbox_pending_but_task_succeeded(self):
        (self.source / "notification.mp3").write_bytes(b"recording")

        def failing_notifier(*args):
            raise OSError("系统通知暂不可用")

        service = AppService(self.root / "config.json", initial_config=self.config(),
                             pipeline_factory=lambda c: Pipeline(c, transcriber=FakeTranscriber()),
                             notifier=failing_notifier)
        service.start()
        deadline = time.time() + WAIT_TIMEOUT
        while time.time() < deadline and service.snapshot()["summary"]["completed"] < 1:
            time.sleep(0.03)
        snapshot = service.snapshot()
        self.assertEqual(snapshot["summary"]["completed"], 1)
        with service.database.connection() as connection:
            pending = connection.execute("SELECT COUNT(*) FROM notifications WHERE sent_at IS NULL AND last_error IS NOT NULL").fetchone()[0]
        self.assertGreaterEqual(pending, 1)
        service.stop()

    def test_retry_action_resumes_failed_task_and_notifies_completion(self):
        (self.source / "retry.mp3").write_bytes(b"recording")

        class FailOnce(FakeTranscriber):
            def __init__(self):
                self.calls = 0

            def transcribe(self, audio_path, *, task_id, content_hash, source_filename):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("模型暂时失败")
                return super().transcribe(audio_path, task_id=task_id, content_hash=content_hash, source_filename=source_filename)

        transcriber = FailOnce()
        service = AppService(self.root / "config.json", initial_config=self.config(),
                             pipeline_factory=lambda c: Pipeline(c, transcriber=transcriber), notifier=lambda *args: None)
        service.start()
        deadline = time.time() + WAIT_TIMEOUT
        while time.time() < deadline and service.snapshot()["summary"]["failed"] < 1:
            time.sleep(0.03)
        failed_task = service.snapshot()["tasks"][0]
        response = service.enqueue("retry", task_id=failed_task["id"])
        self.assertTrue(response["accepted"])
        deadline = time.time() + WAIT_TIMEOUT
        while time.time() < deadline and service.snapshot()["summary"]["completed"] < 1:
            time.sleep(0.03)
        self.assertEqual(service.snapshot()["summary"]["completed"], 1)
        self.assertEqual(transcriber.calls, 2)
        service.stop()

    def test_retry_action_reports_task_failure_instead_of_false_success(self):
        (self.source / "retry-fails.mp3").write_bytes(b"recording")

        class AlwaysFail(FakeTranscriber):
            def transcribe(self, audio_path, *, task_id, content_hash, source_filename):
                raise RuntimeError("模型仍不可用")

        service = AppService(self.root / "config.json", initial_config=self.config(),
                             pipeline_factory=lambda c: Pipeline(c, transcriber=AlwaysFail()), notifier=lambda *args: None)
        service.start()
        deadline = time.time() + WAIT_TIMEOUT
        while time.time() < deadline and service.snapshot()["summary"]["failed"] < 1:
            time.sleep(0.03)
        failed_task = service.snapshot()["tasks"][0]
        response = service.enqueue("retry", task_id=failed_task["id"])
        self.assertTrue(response["accepted"])
        deadline = time.time() + WAIT_TIMEOUT
        action = None
        while time.time() < deadline:
            action = service.action(response["action_id"])
            if action and action["status"] != "queued":
                break
            time.sleep(0.03)
        self.assertEqual(action["status"], "failed")
        self.assertIn("模型仍不可用", action["error"])
        service.stop()

    @unittest.skipUnless(platform_support.is_macos(), "launchd is macOS-only")
    def test_login_start_only_creates_and_removes_its_own_launch_agent(self):
        from plugscribe import startup

        target = self.root / "LaunchAgents" / "com.plugscribe.app.plist"
        with patch.object(startup, "plist_path", return_value=target), patch.object(startup, "_launchctl", return_value=None):
            enabled = startup.set_enabled(True, config_path=self.root / "config.json", app_data_dir=self.app_data)
            self.assertTrue(enabled["accepted"])
            self.assertTrue(startup.enabled())
            disabled = startup.set_enabled(False, config_path=self.root / "config.json", app_data_dir=self.app_data)
            self.assertTrue(disabled["accepted"])
            self.assertFalse(target.exists())

            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"not PlugScribe")
            foreign = startup.set_enabled(False, config_path=self.root / "config.json", app_data_dir=self.app_data)
            self.assertFalse(foreign["accepted"])
            self.assertTrue(target.exists())

    def test_http_write_boundary_and_recorded_open_path(self):
        opened: list[Path] = []
        (self.source / "memo.wav").write_bytes(b"recording")
        service = AppService(self.root / "config.json", initial_config=self.config(),
                             pipeline_factory=lambda c: Pipeline(c, transcriber=FakeTranscriber()),
                             notifier=lambda *args: None, opener=lambda path: opened.append(path))
        from plugscribe.ui import create_server

        try:
            server = create_server(service, host="127.0.0.1", port=0)
        except PermissionError as error:
            service.stop()
            self.skipTest(f"当前测试沙箱不允许绑定本地端口：{error}")
        service.start()
        try:
            server_thread = __import__("threading").Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            connection.request("GET", "/")
            response = connection.getresponse()
            page = response.read().decode("utf-8")
            token = re.search(r"const TOKEN='([^']+)'", page).group(1)
            task_deadline = time.time() + WAIT_TIMEOUT
            while time.time() < task_deadline and service.snapshot()["summary"]["completed"] < 1:
                time.sleep(0.03)
            task_id = next(task["id"] for task in service.snapshot()["tasks"] if task["stage"] == "completed")
            def status() -> int:
                response = connection.getresponse()
                response.read()
                return response.status

            connection.request("POST", "/api/actions/scan", body="{}", headers={"Content-Type": "application/json"})
            self.assertEqual(status(), 403)
            connection.request("POST", "/api/actions/open", body='{"task_id":"%s","kind":"markdown"}' % task_id,
                               headers={"Content-Type": "application/json", "X-PlugScribe-Token": token,
                                        "Host": "127.0.0.1:%d" % server.server_port})
            self.assertEqual(status(), 200)
            self.assertTrue(opened and opened[0].name.endswith(".md"))
            connection.request("POST", "/api/actions/retranscribe", body='{"task_id":"%s"}' % task_id,
                               headers={"Content-Type": "application/json", "X-PlugScribe-Token": token,
                                        "Host": "127.0.0.1:%d" % server.server_port})
            self.assertEqual(status(), 200)
            connection.request("POST", "/api/actions/open", body='{"task_id":"%s","kind":"markdown","path":"/tmp/other"}' % task_id,
                               headers={"Content-Type": "application/json", "X-PlugScribe-Token": token,
                                        "Host": "127.0.0.1:%d" % server.server_port})
            self.assertEqual(status(), 200)
            connection.close()
        finally:
            server.shutdown()
            server.server_close()
            service.stop()


if __name__ == "__main__":
    unittest.main()
