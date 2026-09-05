from __future__ import annotations

import http.client
import re
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from plugscribe.app import AppService
from plugscribe.config import Config
from plugscribe.pipeline import Pipeline
from plugscribe.preflight import run_preflight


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
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.source = self.root / "source"
        self.output = self.root / "output"
        self.app_data = self.root / "app-data"
        self.source.mkdir()
        self.model = self.root / "model.bin"
        self.model.write_bytes(b"model")
        self.ffmpeg = self.root / "ffmpeg"
        self.whisper = self.root / "whisper-cli"
        for executable in (self.ffmpeg, self.whisper):
            executable.write_text("#!/bin/sh\n", encoding="utf-8")
            executable.chmod(0o755)

    def tearDown(self):
        self.temp_dir.cleanup()

    def config(self) -> Config:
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
        )

    def values(self, *, source: Path | None = None, output: Path | None = None) -> dict[str, object]:
        config = self.config()
        return {
            "source_dir": str(source or config.source_dir), "output_dir": str(output or config.output_dir),
            "app_data_dir": str(config.app_data_dir), "model_path": str(config.model_path),
            "whisper_cli": config.whisper_cli, "ffmpeg": config.ffmpeg, "language": "zh",
            "scan_interval_seconds": 60, "stable_window_seconds": 0, "retry_backoff_seconds": 0, "threads": 1,
        }

    def test_preflight_allows_unplugged_device_and_rejects_directory_containment(self):
        missing_source = self.root / "not-mounted"
        result = run_preflight(self.values(source=missing_source), self.root / "config.json")
        self.assertTrue(result["ok"])
        self.assertEqual(next(item for item in result["items"] if item["key"] == "source")["status"], "warning")

        dangerous = run_preflight(self.values(output=self.source / "results"), self.root / "config.json")
        self.assertFalse(dangerous["ok"])
        self.assertEqual(next(item for item in dangerous["items"] if item["key"] == "path_boundary")["status"], "error")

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
        result = service.save_configuration(self.values())
        self.assertTrue(result["accepted"])
        self.assertEqual(service.config, Config.load(config_path))
        self.assertEqual(service.worker_start_count, 1)
        service.stop()

    def test_single_worker_lifecycle_and_batch_notification_are_idempotent(self):
        (self.source / "memo.mp3").write_bytes(b"recording")
        notifications: list[tuple[str, str, str | None]] = []
        service = AppService(self.root / "config.json", initial_config=self.config(),
                             pipeline_factory=lambda c: Pipeline(c, transcriber=FakeTranscriber()),
                             notifier=lambda *args: notifications.append(args))
        service.start()
        deadline = time.time() + 3
        while time.time() < deadline and service.snapshot()["summary"]["completed"] < 1:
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
            task_deadline = time.time() + 3
            while time.time() < task_deadline:
                task = service.snapshot()["tasks"]
                if task:
                    break
                time.sleep(0.03)
            task_id = service.snapshot()["tasks"][0]["id"]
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
