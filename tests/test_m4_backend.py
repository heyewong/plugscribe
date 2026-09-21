from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from plugscribe.app import AppService
from plugscribe.config import Config
from plugscribe.credentials import DevelopmentFileCredentialStore, MemoryCredentialStore
from plugscribe.db import Database
from plugscribe.pipeline import Pipeline
from plugscribe.recordings import RecordingService
from plugscribe.titles import DeepSeekTitleGenerator, TitleResult, TitleService, normalize_title, parse_title_json


class FakeGenerator:
    provider = "fake"
    model = "test"
    prompt_version = "test-v1"

    def __init__(self):
        self.calls = 0

    def generate(self, **kwargs):
        self.calls += 1
        return TitleResult("团队项目交付节点讨论", 0.95)


class M4BackendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "library.sqlite3")
        self.now = "2026-09-21T10:00:00+08:00"

    def tearDown(self):
        self.tmp.cleanup()

    def create_task(self, task_id="task-1", text="团队讨论项目交付节点和负责人，确定本周完成验收并安排下一步工作"):
        result = Path(self.tmp.name) / f"{task_id}.json"
        result.write_text(json.dumps({"text": text}, ensure_ascii=False), encoding="utf-8")
        self.db.create_task({
            "id": task_id, "content_hash": task_id + "-hash", "original_filename": "260921_1000.mp3",
            "source_path": "/Volumes/REC/260921_1000.mp3", "source_size": 1, "source_mtime_ns": 1,
            "source_mtime": self.now, "discovered_at": self.now, "imported_at": self.now,
            "imported_path": "/tmp/copy.mp3", "result_path": str(result), "transcript_hash": task_id + "-text",
            "stage": "completed", "status": "succeeded", "created_at": self.now, "updated_at": self.now,
        })

    def test_m4_tables_and_repeatable_migration(self):
        with self.db.connection() as connection:
            names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"recording_titles", "devices", "sources", "ingest_batch_items"}.issubset(names))
        Database(Path(self.tmp.name) / "library.sqlite3")

    def test_disconnected_source_retains_identity_after_connection(self):
        root = Path(self.tmp.name)
        source = root / "recorder" / "recordings"
        config = Config(source_dir=source, output_dir=root / "output",
                        app_data_dir=root / "app-data", model_path=root / "model.bin")
        pipeline = Pipeline(config, transcriber=object())
        first_source, first_device = pipeline._source_for_root(source, connected=False)
        source.mkdir(parents=True)
        second_source, second_device = pipeline._source_for_root(source, connected=True)
        self.assertEqual((first_source, first_device), (second_source, second_device))
        self.assertEqual(len(pipeline.db.list_devices()), 1)

    def test_orphaned_legacy_device_is_not_shown(self):
        root = Path(self.tmp.name)
        source = root / "recorder"
        source.mkdir()
        config = Config(source_dir=source, output_dir=root / "output",
                        app_data_dir=root / "app-data", model_path=root / "model.bin")
        service = AppService(root / "config.json", initial_config=config,
                             pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
                             credential_store=MemoryCredentialStore())
        database = service.database
        database.upsert_device({"stable_key": "filesystem-device:0", "model": "ghost"})
        service._pipeline._source_for_root(source, connected=True)
        self.assertEqual(len(service.devices()), 1)
        self.assertEqual(service.devices()[0]["stable_key"], f"filesystem-volume:{source.resolve()}")

    def test_device_metadata_uses_recorder_model_not_recording_folder(self):
        root = Path(self.tmp.name)
        source = root / "REC_FILE"
        source.mkdir()
        config = Config(source_dir=source, output_dir=root / "output",
                        app_data_dir=root / "app-data", model_path=root / "model.bin")
        pipeline = Pipeline(config, transcriber=object())
        with patch("plugscribe.pipeline.device_info", return_value={
            "manufacturer": "Sony Corporation", "model": "ICD-PX470", "volume": "REC_SDCARD",
        }):
            pipeline._source_for_root(source, connected=True)
        with patch("plugscribe.pipeline.device_info", return_value={
            "manufacturer": None, "model": None, "volume": "REC_SDCARD",
        }):
            pipeline._source_for_root(source, connected=False)
        device = pipeline.db.list_devices()[0]
        self.assertEqual(device["model"], "ICD-PX470")
        self.assertEqual(device["manufacturer"], "Sony Corporation")
        self.assertEqual(device["volume_name"], "REC_SDCARD")

    def test_single_source_batch_is_visible_on_its_device(self):
        root = Path(self.tmp.name)
        source = root / "recorder"
        source.mkdir()
        config = Config(source_dir=source, output_dir=root / "output",
                        app_data_dir=root / "app-data", model_path=root / "model.bin")
        service = AppService(root / "config.json", initial_config=config,
                             pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
                             credential_store=MemoryCredentialStore(), notifier=lambda *_args: None)
        service._run_scan()
        device = service.devices()[0]
        self.assertEqual(device["batch"]["source_id"], device["sources"][0]["id"])

    def test_recording_list_and_detail_include_title_and_sources(self):
        self.create_task()
        device = self.db.upsert_device({"stable_key": "filesystem-device:1", "model": "Recorder"})
        source = self.db.upsert_source({"device_id": device, "root_path": "/Volumes/REC", "display_name": "采访录音笔"})
        self.db.add_source("task-1", {"source_path": "/Volumes/REC/260921_1000.mp3", "source_device_id": device,
                                       "source_size": 1, "source_mtime_ns": 1, "source_mtime": self.now}, self.now,
                           source_id=source)
        self.db.upsert_title("task-1", {"title": "团队项目交付节点讨论", "source": "llm", "status": "succeeded"})
        service = RecordingService(self.db)
        self.assertEqual(service.list(query="团队")["items"][0]["topic_title"], "团队项目交付节点讨论")
        detail = service.get("task-1")
        self.assertEqual(detail["sources"][0]["source_name"], "采访录音笔")

    def test_library_duration_is_audio_length_not_processing_time(self):
        self.create_task()
        with self.db.connection() as connection:
            connection.execute("UPDATE tasks SET duration_seconds=660 WHERE id='task-1'")
        with patch("plugscribe.recordings._audio_duration", return_value=4408.0):
            recording = RecordingService(self.db).get("task-1")
        self.assertEqual(recording["duration_seconds"], 4408.0)
        self.assertEqual(recording["processing_seconds"], 660)

    def test_title_service_is_idempotent_and_protects_manual_title(self):
        self.create_task()
        generator = FakeGenerator()
        service = TitleService(self.db, generator)
        first = service.generate_for_task("task-1")
        second = service.generate_for_task("task-1")
        self.assertEqual(first["status"], "succeeded")
        self.assertEqual(second["title"], first["title"])
        self.assertEqual(generator.calls, 1)
        service.set_manual_title("task-1", "用户手工指定主题")
        service.generate_for_task("task-1")
        self.assertEqual(self.db.title_for_task("task-1")["source"], "manual")
        self.assertEqual(generator.calls, 1)

    def test_title_validation_and_credential_file_permissions(self):
        self.assertEqual(normalize_title("“团队项目交付节点讨论。”"), "团队项目交付节点讨论")
        with self.assertRaises(Exception):
            parse_title_json('{"title":"太短"}')
        store = MemoryCredentialStore({"deepseek": "test-key"})
        self.assertEqual(store.get("deepseek"), "test-key")
        key = Path(self.tmp.name) / "key"
        key.write_text("test-key\n", encoding="utf-8")
        key.chmod(0o600)
        self.assertEqual(DevelopmentFileCredentialStore(key).get(), "test-key")
        key.chmod(0o644)
        with self.assertRaises(PermissionError):
            DevelopmentFileCredentialStore(key).get()

    def test_public_settings_are_write_only_and_enable_title_pipeline(self):
        root = Path(self.tmp.name)
        source = root / "source"
        source.mkdir()
        config = Config(
            source_dir=source,
            output_dir=root / "output",
            app_data_dir=root / "app-data",
            model_path=root / "model.bin",
            title_enabled=True,
        )
        service = AppService(
            root / "config.json",
            initial_config=config,
            credential_store=MemoryCredentialStore({"deepseek": "never-return-this"}),
        )
        settings = service.public_settings()
        self.assertTrue(settings["title_credentials_configured"])
        self.assertNotIn("minimax_api_key_file", settings)
        self.assertNotIn("stt_hub_api_key_file", settings)
        self.assertNotIn("never-return-this", json.dumps(settings))
        self.assertIsNotNone(service._pipeline.title_service)

    def test_exit_requires_confirmation_while_worker_is_alive(self):
        root = Path(self.tmp.name)
        source = root / "source"
        source.mkdir()
        config = Config(source_dir=source, output_dir=root / "output", app_data_dir=root / "app-data", model_path=root / "model.bin")
        service = AppService(root / "config.json", initial_config=config,
                             pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
                             credential_store=MemoryCredentialStore())

        class LiveThread:
            def is_alive(self):
                return True

        service._worker_thread = LiveThread()
        service._worker_status = "running"
        rejected = service.request_exit()
        self.assertFalse(rejected["accepted"])
        self.assertTrue(rejected["requires_confirmation"])
        self.assertEqual(service.worker_status, "running")
        service._worker_thread = None
        service._worker_status = "stopped"

    def test_exit_without_worker_is_idempotently_accepted(self):
        root = Path(self.tmp.name)
        source = root / "source"
        source.mkdir()
        config = Config(source_dir=source, output_dir=root / "output", app_data_dir=root / "app-data", model_path=root / "model.bin")
        service = AppService(root / "config.json", initial_config=config,
                             pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
                             credential_store=MemoryCredentialStore())
        result = service.request_exit(confirm=False)
        self.assertTrue(result["accepted"])
        self.assertEqual(service.worker_status, "stopped")

    def test_deepseek_request_uses_bounded_non_thinking_json_output(self):
        captured = {}

        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps({"choices": [{"message": {"content": '{"title":"团队项目交付节点讨论","confidence":0.9}'}}]}).encode()

        def opener(request, timeout):
            captured["body"] = json.loads(request.data)
            captured["timeout"] = timeout
            return Response()

        generator = DeepSeekTitleGenerator(MemoryCredentialStore({"deepseek": "test-key"}), opener=opener)
        result = generator.generate(filename="memo.mp3", recorded_at=self.now, transcript="团队讨论项目交付节点和负责人，确定本周完成验收并安排下一步工作")
        self.assertEqual(result.title, "团队项目交付节点讨论")
        self.assertEqual(captured["body"]["response_format"], {"type": "json_object"})
        self.assertEqual(captured["body"]["thinking"], {"type": "disabled"})
        self.assertEqual(captured["body"]["max_tokens"], 128)


if __name__ == "__main__":
    unittest.main()
