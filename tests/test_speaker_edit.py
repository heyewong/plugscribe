import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from plugscribe.app import AppService
from plugscribe.config import Config
from plugscribe.credentials import MemoryCredentialStore
from plugscribe.export import ExportError, Exporter
from plugscribe.pipeline import Pipeline
from plugscribe.speakers import edit_speaker
from plugscribe.util import atomic_write_json, file_hash


class SpeakerEditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = Config(source_dir=self.root / "source", output_dir=self.root / "output",
                             app_data_dir=self.root / "app", model_path=self.root / "model",
                             output_formats=frozenset({"markdown", "txt", "srt"}))
        self.service = AppService(self.root / "config.json", initial_config=self.config,
                                  pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
                                  credential_store=MemoryCredentialStore())
        self.payload = {"text": "第一句。第二句。第三句。", "segments": [
            {"start": 1, "end": 3, "text": "第一句。", "speaker": "S1", "provider_speaker": "P0"},
            {"start": 4, "end": 6, "text": "第二句。", "speaker": "S3"},
            {"start": 7, "end": 9, "text": "第三句。", "speaker": "S3"}],
            "speaker_turns": [{"start": 4, "end": 9, "speaker": "S3"}],
            "processing": {"n_speakers": 4, "speaker_identity_verified": False}}
        self.audio = self.root / "original.mp3"
        self.audio.write_bytes(b"test audio unchanged")
        self.payload.update({"task_id": "recording", "content_hash": file_hash(self.audio), "source_filename": "original.mp3"})
        self.result = self.root / "result.json"
        atomic_write_json(self.result, self.payload)
        self.service.database.create_task({"id": "recording", "content_hash": file_hash(self.audio),
            "original_filename": "original.mp3", "source_path": str(self.audio), "source_size": 20,
            "source_mtime_ns": 1, "source_mtime": "2026-10-13", "discovered_at": "2026-10-13",
            "imported_at": "2026-10-13", "imported_path": str(self.audio), "result_path": str(self.result),
            "stage": "completed", "status": "succeeded", "created_at": "2026-10-13", "updated_at": "2026-10-13"})
        db = self.service.database
        exported = Exporter(self.config.output_dir, formats=self.config.output_formats).export(db.task_by_id("recording"), self.payload)
        db.update_task("recording", **exported)

    def tearDown(self):
        self.temp.cleanup()

    def test_whole_recording_rename_merge_survives_reload_and_updates_all_exports(self):
        before_audio = self.audio.read_bytes()
        self.service.edit_recording_speaker("recording", {"speaker": "S1", "name": "宝爷"})
        # User selects the already named speaker, rather than editing sentences.
        with patch("plugscribe.export.atomic_copy_verified", side_effect=AssertionError("must not copy audio")):
            self.service.edit_recording_speaker("recording", {"speaker": "S3", "target": "S1"})
        loaded = json.loads(self.result.read_text(encoding="utf-8"))
        self.assertEqual([s["speaker"] for s in loaded["segments"]], ["S1"] * 3)
        self.assertEqual(loaded["speaker_names"], {"S1": "宝爷"})
        self.assertEqual(loaded["segments"][1]["original_speaker"], "S3")
        self.assertEqual(loaded["speaker_turns"][0]["speaker"], "S1")
        self.assertEqual(loaded["segments"][0]["provider_speaker"], "P0")
        self.assertEqual(loaded["text"], self.payload["text"])
        self.assertEqual([(s["start"], s["end"], s["text"]) for s in loaded["segments"]],
                         [(s["start"], s["end"], s["text"]) for s in self.payload["segments"]])
        self.assertEqual(loaded["processing"]["n_speakers"], 4)
        self.assertEqual(loaded["processing"]["n_speaker_labels"], 1)
        self.assertFalse(loaded["processing"]["speaker_identity_verified"])
        self.assertEqual(self.audio.read_bytes(), before_audio)
        task = self.service.database.task_by_id("recording")
        for kind in ("markdown", "txt", "srt"):
            path = Path(task[f"{kind}_path"])
            self.assertEqual(path.read_text(encoding="utf-8").count("宝爷"), 3)
            self.assertEqual(file_hash(path), task[f"{kind}_hash"])
        self.assertEqual(file_hash(self.result), task["result_hash"])
        reloaded = AppService(self.root / "config.json", initial_config=self.config,
                              pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
                              credential_store=MemoryCredentialStore())
        self.assertEqual(reloaded.recording("recording")["preview"]["speaker_names"], {"S1": "宝爷"})

    def test_duplicate_name_merges_and_invalid_requests_do_not_change_result(self):
        named = edit_speaker(self.payload, "S1", name="宝爷")
        merged = edit_speaker(named, "S3", name="宝爷")
        self.assertEqual({s["speaker"] for s in merged["segments"]}, {"S1"})
        original = self.result.read_bytes()
        for values in ({"speaker": "missing", "name": "宝爷"}, {"speaker": "S1", "name": ""},
                       {"speaker": "S1", "target": "missing"}, {"speaker": "S1", "name": "A\nB"}):
            with self.assertRaises(ValueError):
                self.service.edit_recording_speaker("recording", values)
        self.assertEqual(self.result.read_bytes(), original)

    def test_rename_does_not_insert_uncertainty_messages_into_exports(self):
        unknown = {"start": 9.1, "end": 9.4, "text": "原话保留。", "speaker_status": "ambiguous"}
        self.payload["segments"].append(unknown)
        self.payload["processing"]["diarization_warnings"] = ["ambiguous_speaker_segments"]
        atomic_write_json(self.result, self.payload)
        self.service.edit_recording_speaker("recording", {"speaker": "S1", "name": "黄河"})
        task = self.service.database.task_by_id("recording")
        for kind in ("markdown", "txt", "srt"):
            content = Path(task[f"{kind}_path"]).read_text(encoding="utf-8")
            self.assertIn("原话保留。", content)
            self.assertIn("黄河", content)
            self.assertNotIn("待确认", content)
        stored = json.loads(self.result.read_text(encoding="utf-8"))
        self.assertEqual(stored["segments"][-1], unknown)
        self.assertIn("00:00:09,100 --> 00:00:09,400", Path(task["srt_path"]).read_text(encoding="utf-8"))

    def test_user_edited_markdown_is_preserved(self):
        old = Path(self.service.database.task_by_id("recording")["markdown_path"])
        old.write_text("用户手工修改的稿件", encoding="utf-8")
        self.service.edit_recording_speaker("recording", {"speaker": "S1", "name": "宝爷"})
        new = Path(self.service.database.task_by_id("recording")["markdown_path"])
        self.assertNotEqual(old, new)
        self.assertEqual(old.read_text(encoding="utf-8"), "用户手工修改的稿件")
        self.assertIn("宝爷", new.read_text(encoding="utf-8"))

    def test_export_failure_keeps_correction_and_allows_export_retry(self):
        with patch.object(Exporter, "rewrite", side_effect=ExportError("disk full")):
            with self.assertRaisesRegex(ValueError, "修改已保存"):
                self.service.edit_recording_speaker("recording", {"speaker": "S1", "name": "宝爷"})
        task = self.service.database.task_by_id("recording")
        self.assertEqual(task["failed_stage"], "export")
        self.assertEqual(json.loads(self.result.read_text(encoding="utf-8"))["speaker_names"], {"S1": "宝爷"})
        self.service._pipeline.retry("recording")
        task = self.service.database.task_by_id("recording")
        self.assertEqual(task["stage"], "completed")
        self.assertIn("宝爷", Path(task["markdown_path"]).read_text(encoding="utf-8"))

    def test_active_transcription_cannot_be_edited(self):
        self.service.database.update_task("recording", stage="transcribing", status="running")
        with self.assertRaisesRegex(ValueError, "等待"):
            self.service.edit_recording_speaker("recording", {"speaker": "S1", "name": "宝爷"})
