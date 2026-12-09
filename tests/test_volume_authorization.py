from __future__ import annotations

import os
import tempfile
import time
import unittest
import wave
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from plugscribe.app import AppService
from plugscribe.config import Config
from plugscribe.credentials import MemoryCredentialStore
from plugscribe.pipeline import Pipeline
from plugscribe.volume_identity import windows_volume_identity


class FakeTranscriber:
    def __init__(self):
        self.calls = 0

    def transcribe(self, audio_path: Path, *, task_id: str, content_hash: str, source_filename: str):
        self.calls += 1
        return {
            "schema_version": 1,
            "task_id": task_id,
            "content_hash": content_hash,
            "source_filename": source_filename,
            "text": "测试录音。",
            "segments": [{"start": 0.0, "end": 1.0, "text": "测试录音。"}],
            "processing": {"engine": "fake", "model": "test", "language": "zh"},
        }


class FakeVolumeAPI:
    def __init__(self, serial: int = 0x1234):
        self.serial = serial

    def GetVolumeInformationW(self, path: str) -> int:
        return self.serial


def write_wav(path: Path) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\0\0" * 800)


class VolumeAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.config = Config(
            source_dir=self.source,
            output_dir=self.root / "output",
            app_data_dir=self.root / "app-data",
            model_path=self.root / "model.bin",
            stable_window_seconds=0,
            retry_backoff_seconds=0,
            scan_interval_seconds=0.01,
        )
        self.transcriber = FakeTranscriber()
        self.pipeline = Pipeline(self.config, transcriber=self.transcriber, clock=time.time)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_unrelated_removable_drive_never_becomes_a_scan_root(self):
        rogue = self.root / "rogue-drive"
        (rogue / "RECORD").mkdir(parents=True)
        write_wav(rogue / "RECORD" / "unrelated.wav")
        with patch("plugscribe.pipeline.platform_support.is_windows", return_value=True), \
             patch("plugscribe.pipeline.removable_drive_roots", return_value=(rogue / "RECORD",)), \
             patch("plugscribe.pipeline.volume_is_removable", side_effect=lambda path: Path(path).is_relative_to(rogue)), \
             patch("plugscribe.pipeline.volume_identity", side_effect=lambda path: "windows-volume-serial:rogue" if Path(path).is_relative_to(rogue) else None):
            candidates = self.pipeline.discover_volume_candidates()
            self.assertEqual([item["root"] for item in candidates], [str((rogue / "RECORD").resolve())])
            result = self.pipeline.scan_once()
        self.assertEqual(result["files_seen"], 0)
        self.assertEqual(result["actions"], [])
        self.assertEqual(self.transcriber.calls, 0)
        self.assertEqual(self.pipeline.db.list_tasks(), [])

    def test_new_volume_identity_on_configured_source_requires_confirmation(self):
        write_wav(self.source / "new.wav")
        config = replace(self.config, authorized_volumes=("windows-volume-serial:old",))
        pipeline = Pipeline(config, transcriber=self.transcriber, clock=time.time)
        with patch("plugscribe.pipeline.volume_is_removable", return_value=True), \
             patch("plugscribe.pipeline.volume_identity", return_value="windows-volume-serial:new"):
            result = pipeline.scan_once()
        self.assertEqual(len(result["pending_volumes"]), 1)
        self.assertEqual(result["actions"], [])
        self.assertEqual(self.transcriber.calls, 0)
        self.assertEqual(pipeline.db.list_tasks(), [])

    def test_authorized_recorder_still_transcribes_automatically(self):
        write_wav(self.source / "meeting.wav")
        config = replace(self.config, authorized_volumes=("windows-volume-serial:recorder",))
        pipeline = Pipeline(config, transcriber=self.transcriber, clock=time.time)
        with patch("plugscribe.pipeline.volume_is_removable", return_value=True), \
             patch("plugscribe.pipeline.volume_identity", return_value="windows-volume-serial:recorder"):
            result = pipeline.scan_once()
        self.assertEqual(result["pending_volumes"], [])
        self.assertEqual(result["actions"][0]["action"], "processed")
        self.assertEqual(self.transcriber.calls, 1)

    def test_legacy_config_keeps_configured_recorder_working(self):
        write_wav(self.source / "legacy.wav")
        self.assertIsNone(self.config.authorized_volumes)
        with patch("plugscribe.pipeline.volume_is_removable", return_value=True), \
             patch("plugscribe.pipeline.volume_identity", return_value="windows-volume-serial:legacy"):
            result = self.pipeline.scan_once()
        self.assertEqual(result["actions"][0]["action"], "processed")
        self.assertEqual(self.transcriber.calls, 1)

    def test_pause_auto_transcription_imports_without_calling_provider(self):
        write_wav(self.source / "paused.wav")
        paused = replace(self.config, auto_transcribe=False)
        service = AppService(
            self.root / "config.json",
            initial_config=paused,
            pipeline_factory=lambda value: Pipeline(value, transcriber=self.transcriber, clock=time.time),
            credential_store=MemoryCredentialStore(),
            notifier=lambda *_args: None,
        )
        with patch("plugscribe.pipeline.volume_is_removable", return_value=False), \
             patch("plugscribe.pipeline.volume_identity", return_value=None):
            service._run_scan()
        self.assertEqual(self.transcriber.calls, 0)
        task = service.database.list_tasks()[0]
        self.assertEqual(task["stage"], "imported")

        service._activate(replace(paused, auto_transcribe=True))
        with patch("plugscribe.pipeline.volume_is_removable", return_value=False), \
             patch("plugscribe.pipeline.volume_identity", return_value=None):
            service._run_scan()
        self.assertEqual(self.transcriber.calls, 1)
        self.assertEqual(service.database.list_tasks()[0]["stage"], "completed")

    def test_authorizing_a_volume_does_not_require_transcription_credentials(self):
        rogue = self.root / "rogue-drive"
        candidate = rogue / "RECORD"
        candidate.mkdir(parents=True)
        write_wav(candidate / "recording.wav")
        ffmpeg = self.root / "ffmpeg"
        ffprobe = self.root / ("ffprobe.exe" if os.name == "nt" else "ffprobe")
        for executable in (ffmpeg, ffprobe):
            executable.write_text("#!/bin/sh\n", encoding="utf-8")
            executable.chmod(0o755)
        config = replace(
            self.config,
            ffmpeg=str(ffmpeg),
            transcription_provider="minimax",
            minimax_api_key_file=None,
        )
        service = AppService(
            self.root / "config.json",
            initial_config=config,
            pipeline_factory=lambda value: Pipeline(value, transcriber=self.transcriber, clock=time.time),
            credential_store=MemoryCredentialStore(),
            notifier=lambda *_args: None,
        )
        root = str(candidate.resolve())
        def fake_identity(path):
            resolved = Path(path).resolve()
            return "windows-volume-serial:rogue" if resolved == candidate.resolve() else "windows-volume-serial:existing"

        with patch("plugscribe.pipeline.volume_is_removable", return_value=True), \
             patch("plugscribe.pipeline.volume_identity", side_effect=fake_identity), \
             patch("plugscribe.app.volume_identity", side_effect=fake_identity), \
             patch("plugscribe.pipeline.Pipeline.discover_volume_candidates", return_value=({"root": root},)), \
             patch.object(service, "start"):
            result = service.authorize_volume(root)
        self.assertTrue(result["accepted"], result)
        self.assertIn("windows-volume-serial:rogue", service.config.authorized_volumes or ())
        self.assertIn(root, {str(Path(item).resolve()) for item in service.config.source_dirs})

    def test_windows_volume_identity_uses_serial_number(self):
        self.assertEqual(
            windows_volume_identity("D:/", api=FakeVolumeAPI(0x1234)),
            "windows-volume-serial:00001234",
        )


if __name__ == "__main__":
    unittest.main()
