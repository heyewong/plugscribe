from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from plugscribe.config import Config
from plugscribe.benchmark import markdown_report, run_benchmark
from plugscribe.chunking import SilenceDetectionUnavailable, SilenceGap, parse_silencedetect, plan_chunks
from plugscribe.export import ExportError, Exporter
from plugscribe.pipeline import Pipeline
from plugscribe.transcription import (
    MiniMaxTranscriber,
    Segment,
    WhisperCppTranscriber,
    _merge_overlap_duplicates,
    transcript_from_engine_json,
)


class FakeTranscriber:
    def __init__(self, *, speech: bool = True):
        self.calls = 0
        self.speech = speech

    def transcribe(self, audio_path: Path, *, task_id: str, content_hash: str, source_filename: str):
        self.calls += 1
        if not self.speech:
            return {
                "schema_version": 1,
                "task_id": task_id,
                "content_hash": content_hash,
                "source_filename": source_filename,
                "text": "",
                "segments": [],
                "processing": {"engine": "fake", "model": "test", "language": "zh"},
            }
        return {
            "schema_version": 1,
            "task_id": task_id,
            "content_hash": content_hash,
            "source_filename": source_filename,
            "text": "这是测试录音。",
            "segments": [{"start": 1.2, "end": 3.4, "text": "这是测试录音。"}],
            "processing": {"engine": "fake", "model": "test", "language": "zh"},
        }


class FailingOnceExporter:
    def __init__(self, output_root: Path):
        self.delegate = Exporter(output_root)
        self.failed = False

    def export(self, task, transcript):
        if not self.failed:
            self.failed = True
            raise ExportError("测试导出失败")
        return self.delegate.export(task, transcript)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.root = root
        self.source = root / "source"
        self.output = root / "output"
        self.app_data = root / "app-data"
        self.source.mkdir()
        self.config = Config(
            source_dir=self.source,
            output_dir=self.output,
            app_data_dir=self.app_data,
            model_path=root / "model.bin",
            stable_window_seconds=0,
            retry_backoff_seconds=0,
            scan_interval_seconds=0.01,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_pipeline(self, transcriber=None, exporter=None, copy_func=None, clock=None):
        return Pipeline(
            self.config,
            transcriber=transcriber or FakeTranscriber(),
            exporter=exporter,
            copy_func=copy_func,
            clock=clock or time.time,
        )

    def test_normal_import_exports_timestamped_markdown_and_exact_audio_copy(self):
        source_file = self.source / "meeting.WAV"
        source_bytes = b"fake wav bytes"
        source_file.write_bytes(source_bytes)
        transcriber = FakeTranscriber()
        pipeline = self.make_pipeline(transcriber)

        result = pipeline.scan_once()

        self.assertEqual(result["actions"][0]["action"], "processed")
        self.assertEqual(transcriber.calls, 1)
        tasks = pipeline.db.list_tasks()
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        output_dir = Path(task["output_dir"])
        self.assertEqual((output_dir / "original.wav").read_bytes(), source_bytes)
        self.assertTrue((output_dir / "transcript.json").is_file())
        markdown = Path(task["markdown_path"]).read_text(encoding="utf-8")
        self.assertIn("[00:00:01] 这是测试录音。", markdown)
        self.assertIn("[original](original.wav)", markdown)
        payload = json.loads((output_dir / "transcript.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["segments"][0]["start"], 1.2)

    def test_retranscribe_completed_task_ignores_result_cache_and_keeps_old_json(self):
        source_file = self.source / "retranscribe.mp3"
        source_file.write_bytes(b"fake audio")
        transcriber = FakeTranscriber()
        pipeline = self.make_pipeline(transcriber)

        pipeline.scan_once()
        task = pipeline.db.list_tasks()[0]
        old_result_path = Path(task["result_path"])
        self.assertEqual(transcriber.calls, 1)

        self.assertEqual(pipeline.retranscribe(task["id"]), [task["id"]])

        refreshed = pipeline.db.task_by_id(task["id"])
        self.assertEqual(transcriber.calls, 2)
        self.assertEqual(refreshed["stage"], "completed")
        self.assertNotEqual(refreshed["result_path"], str(old_result_path))
        self.assertTrue(old_result_path.is_file())
        self.assertTrue(Path(refreshed["result_path"]).is_file())

    def test_same_content_is_deduplicated_but_sources_are_recorded(self):
        first = self.source / "one.mp3"
        second = self.source / "two.m4a"
        first.write_bytes(b"same audio")
        second.write_bytes(b"same audio")
        transcriber = FakeTranscriber()
        pipeline = self.make_pipeline(transcriber)

        pipeline.scan_once()

        self.assertEqual(len(pipeline.db.list_tasks()), 1)
        self.assertEqual(transcriber.calls, 1)
        with pipeline.db.connection() as connection:
            count = connection.execute("SELECT COUNT(*) FROM task_sources").fetchone()[0]
        self.assertEqual(count, 2)

    def test_repeat_scan_uses_verified_local_copy_fast_path_without_hashing_source(self):
        source_file = self.source / "already-imported.mp3"
        source_file.write_bytes(b"stable recording")
        pipeline = self.make_pipeline(FakeTranscriber())
        pipeline.scan_once()
        first = pipeline.db.list_tasks()[0]
        self.assertTrue(Path(first["imported_path"]).is_file())

        # A recurring scan may stat the USB file to compare the known
        # signature, but it must not open it for hashing again.
        with patch("plugscribe.pipeline.file_hash", side_effect=AssertionError("source hash should be skipped")):
            result = pipeline.scan_once()
        self.assertEqual(result["actions"][0]["action"], "duplicate")
        self.assertTrue(result["actions"][0]["fast_path"])

    def test_fast_path_falls_back_when_verified_local_copy_is_missing(self):
        source_file = self.source / "repair-needed.mp3"
        source_file.write_bytes(b"stable recording")
        pipeline = self.make_pipeline(FakeTranscriber())
        pipeline.scan_once()
        task = pipeline.db.list_tasks()[0]
        Path(task["imported_path"]).unlink()

        with patch("plugscribe.pipeline.file_hash", wraps=__import__("plugscribe.util", fromlist=["file_hash"]).file_hash) as hashed:
            result = pipeline.scan_once()
        self.assertEqual(result["actions"][0]["action"], "reimported")
        self.assertGreater(hashed.call_count, 0)
        self.assertTrue(Path(pipeline.db.task_by_id(task["id"])["imported_path"]).is_file())

    def test_cross_device_duplicate_source_uses_fast_path_on_later_scans(self):
        second_source = self.root / "second-device"
        second_source.mkdir()
        (self.source / "device-a.mp3").write_bytes(b"same recording from two devices")
        (second_source / "device-b.mp3").write_bytes(b"same recording from two devices")
        config = Config(
            source_dir=self.source,
            sources=(self.source, second_source),
            output_dir=self.output,
            app_data_dir=self.app_data,
            model_path=self.root / "model.bin",
            stable_window_seconds=0,
            retry_backoff_seconds=0,
            scan_interval_seconds=0.01,
        )
        pipeline = Pipeline(config, transcriber=FakeTranscriber())
        first = pipeline.scan_once()
        self.assertEqual(len(pipeline.db.list_tasks()), 1)
        self.assertEqual(sum(1 for action in first["actions"] if action["action"] == "duplicate"), 1)
        with pipeline.db.connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM task_sources").fetchone()[0], 2)

        with patch("plugscribe.pipeline.file_hash", side_effect=AssertionError("second source hash should be skipped")):
            second = pipeline.scan_once()
        self.assertEqual(len(second["actions"]), 2)
        self.assertTrue(all(action["action"] == "duplicate" and action["fast_path"] for action in second["actions"]))

    def test_macos_appledouble_audio_metadata_is_not_scanned(self):
        (self.source / "._recording.mp3").write_bytes(b"not audio metadata")
        real_audio = self.source / "recording.mp3"
        real_audio.write_bytes(b"real audio")
        pipeline = self.make_pipeline(FakeTranscriber())

        result = pipeline.scan_once()

        self.assertEqual(result["files_seen"], 1)
        self.assertEqual(len(pipeline.db.list_tasks()), 1)

    def test_single_file_scan_does_not_process_other_recordings(self):
        first = self.source / "first.mp3"
        second = self.source / "second.mp3"
        first.write_bytes(b"first audio")
        second.write_bytes(b"second audio")
        pipeline = self.make_pipeline(FakeTranscriber())

        result = pipeline.scan_once(first)

        self.assertEqual(result["files_seen"], 1)
        self.assertEqual(len(pipeline.db.list_tasks()), 1)
        self.assertEqual(pipeline.db.list_tasks()[0]["original_filename"], "first.mp3")

    def test_same_filename_with_different_content_is_not_deduplicated(self):
        source_file = self.source / "recording.wav"
        source_file.write_bytes(b"first")
        transcriber = FakeTranscriber()
        pipeline = self.make_pipeline(transcriber)
        pipeline.scan_once()
        source_file.write_bytes(b"second")

        pipeline.scan_once()

        self.assertEqual(len(pipeline.db.list_tasks()), 2)
        self.assertEqual(transcriber.calls, 2)

    def test_file_is_not_imported_until_stable_window_has_elapsed(self):
        self.config = Config(
            source_dir=self.source,
            output_dir=self.output,
            app_data_dir=self.app_data,
            model_path=self.config.model_path,
            stable_window_seconds=30,
            retry_backoff_seconds=0,
            scan_interval_seconds=0.01,
        )
        now = [1000.0]
        source_file = self.source / "growing.wav"
        source_file.write_bytes(b"part one")
        transcriber = FakeTranscriber()
        pipeline = self.make_pipeline(transcriber, clock=lambda: now[0])

        first = pipeline.scan_once()
        self.assertEqual(first["actions"][0]["action"], "waiting_stable")
        self.assertEqual(transcriber.calls, 0)
        now[0] += self.config.stable_window_seconds
        second = pipeline.scan_once()
        self.assertEqual(second["actions"][0]["action"], "processed")

    def test_interrupted_copy_can_retry_after_source_is_available(self):
        source_file = self.source / "removed-during-copy.wav"
        source_file.write_bytes(b"audio")
        attempts = {"count": 0}

        def copy_func(source, destination, expected_hash):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise IOError("设备在复制时断开")
            from plugscribe.util import atomic_copy_verified

            return atomic_copy_verified(source, destination, expected_hash)

        transcriber = FakeTranscriber()
        pipeline = self.make_pipeline(transcriber, copy_func=copy_func)
        first = pipeline.scan_once()
        self.assertEqual(first["actions"][0]["action"], "failed")
        self.assertEqual(pipeline.db.list_tasks()[0]["failed_stage"], "import")
        self.assertFalse(list((self.app_data / "inbox").glob("*")))

        second = pipeline.scan_once()
        self.assertEqual(second["actions"][0]["action"], "retried")
        self.assertEqual(transcriber.calls, 1)
        self.assertEqual(pipeline.db.list_tasks()[0]["stage"], "completed")

    def test_export_failure_keeps_result_and_retry_does_not_retranscribe(self):
        source_file = self.source / "export-failure.wav"
        source_file.write_bytes(b"audio")
        transcriber = FakeTranscriber()
        exporter = FailingOnceExporter(self.output)
        pipeline = self.make_pipeline(transcriber, exporter=exporter)

        pipeline.scan_once()
        failed = pipeline.db.list_tasks()[0]
        self.assertEqual(failed["failed_stage"], "export")
        self.assertTrue(Path(failed["result_path"]).is_file())
        self.assertEqual(transcriber.calls, 1)

        pipeline.retry(failed["id"])

        completed = pipeline.db.task_by_id(failed["id"])
        self.assertEqual(completed["stage"], "completed")
        self.assertEqual(transcriber.calls, 1)

    def test_retry_never_overwrites_user_edited_markdown(self):
        source_file = self.source / "edited.wav"
        source_file.write_bytes(b"audio")
        pipeline = self.make_pipeline(FakeTranscriber())
        pipeline.scan_once()
        task = pipeline.db.list_tasks()[0]
        original_markdown = Path(task["markdown_path"])
        original_markdown.write_text(original_markdown.read_text(encoding="utf-8") + "\n用户编辑保留。\n", encoding="utf-8")
        pipeline.db.update_task(task["id"], stage="failed", status="failed", failed_stage="export", last_error="测试")

        pipeline.retry(task["id"])

        self.assertIn("用户编辑保留。", original_markdown.read_text(encoding="utf-8"))
        self.assertNotEqual(pipeline.db.task_by_id(task["id"])["markdown_path"], str(original_markdown))

    def test_silent_audio_is_marked_without_inventing_text(self):
        source_file = self.source / "silence.m4a"
        source_file.write_bytes(b"silence")
        pipeline = self.make_pipeline(FakeTranscriber(speech=False))

        pipeline.scan_once()

        task = pipeline.db.list_tasks()[0]
        self.assertEqual(task["stage"], "no_speech")
        markdown = Path(task["markdown_path"]).read_text(encoding="utf-8")
        self.assertIn("未识别到有效语音", markdown)
        self.assertNotIn("这是测试录音", markdown)

    def test_restart_recovers_atomic_import_before_database_commit(self):
        source_file = self.source / "detached.wav"
        source_file.write_bytes(b"audio already copied")
        transcriber = FakeTranscriber()
        pipeline = self.make_pipeline(transcriber)
        metadata = {
            "source_path": str(source_file.resolve()),
            "source_device_id": "st_dev:test",
            "source_size": source_file.stat().st_size,
            "source_mtime_ns": source_file.stat().st_mtime_ns,
            "source_mtime": "2026-09-03T00:00:00+08:00",
        }
        from plugscribe.util import file_hash, atomic_copy_verified

        content_hash = file_hash(source_file)
        values = pipeline._task_values(content_hash, metadata)
        pipeline.db.create_task(values)
        inbox_copy = pipeline.config.app_data_dir / "inbox" / f"{content_hash}.wav"
        atomic_copy_verified(source_file, inbox_copy, content_hash)
        source_file.unlink()

        pipeline.recover()

        task = pipeline.db.task_by_id(values["id"])
        self.assertEqual(task["stage"], "completed")
        self.assertEqual(transcriber.calls, 1)

    def test_missing_source_directory_stays_in_waiting_state(self):
        self.config = Config(
            source_dir=self.source / "not-mounted",
            output_dir=self.output,
            app_data_dir=self.app_data,
            model_path=self.config.model_path,
            stable_window_seconds=0,
            retry_backoff_seconds=0,
            scan_interval_seconds=0.01,
        )
        pipeline = self.make_pipeline(FakeTranscriber())

        result = pipeline.scan_once()

        self.assertFalse(result["source_available"])
        self.assertIn("等待设备", result["message"])
        self.assertEqual(pipeline.db.list_tasks(), [])

    def test_whisper_cpp_json_offsets_are_normalized_to_seconds(self):
        transcript = transcript_from_engine_json(
            {
                "result": {"language": "zh"},
                "transcription": [
                    {"offsets": {"from": 500, "to": 2300}, "text": "你好"}
                ],
            },
            language="auto",
            engine="whisper.cpp",
            model="test.bin",
        )

        self.assertEqual(transcript.segments[0].start, 0.5)
        self.assertEqual(transcript.segments[0].end, 2.3)

    @unittest.skipIf(os.name == "nt", "local whisper adapter is not shipped on Windows")
    def test_whisper_adapter_decodes_audio_and_normalizes_engine_output(self):
        audio_file = self.source / "adapter.wav"
        with wave.open(str(audio_file), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\0\0" * 1600)
        model = self.app_data / "model.bin"
        model.parent.mkdir(parents=True, exist_ok=True)
        model.write_bytes(b"test model marker")
        fake_whisper = self.app_data / "fake-whisper-cli"
        fake_whisper.write_text(
            "#!" + sys.executable + "\n"
            "import json, pathlib, sys\n"
            "base = pathlib.Path(sys.argv[sys.argv.index('-of') + 1])\n"
            "base.with_suffix('.json').write_text(json.dumps({'result': {'language': 'zh'}, 'transcription': [{'offsets': {'from': 500, 'to': 2300}, 'text': '你好'}]}), encoding='utf-8')\n",
            encoding="utf-8",
        )
        fake_whisper.chmod(fake_whisper.stat().st_mode | 0o111)
        transcriber = WhisperCppTranscriber(
            str(fake_whisper), "ffmpeg", model, "zh", threads=1
        )

        result = transcriber.transcribe(
            audio_file, task_id="task", content_hash="hash", source_filename=audio_file.name
        )

        self.assertEqual(result["text"], "你好")
        self.assertEqual(result["segments"][0]["start"], 0.5)
        self.assertEqual(result["processing"]["engine"], "whisper.cpp")

    def test_minimax_adapter_normalizes_speakers_and_offsets_chunks(self):
        audio_file = self.source / "adapter.mp3"
        audio_file.write_bytes(b"audio")
        key_file = self.app_data / "minimax.key"
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_text("sk-test", encoding="utf-8")
        chunk = self.app_data / "chunk.mp3"
        chunk.write_bytes(b"chunk")
        responses = iter([
            {"text": "甲在说话。", "segments": [{"start": 0, "end": 1.5, "text": "甲在说话。", "speaker": 0}], "n_speakers": 2},
            {"text": "乙接着说。", "segments": [{"start": 0.2, "end": 1.1, "text": "乙接着说。", "speaker": 1}], "n_speakers": 2},
        ])

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(next(responses)).encode("utf-8")

        transcriber = MiniMaxTranscriber(key_file, "ffmpeg", chunk_seconds=10)
        with patch.object(transcriber, "_split_audio", return_value=[(chunk, 0), (chunk, 10)]), \
                patch("plugscribe.transcription.urlopen", return_value=FakeResponse()):
            result = transcriber.transcribe(audio_file, task_id="task", content_hash="hash", source_filename=audio_file.name)

        self.assertEqual(result["processing"]["provider"], "minimax")
        self.assertEqual(result["processing"]["chunks"], 2)
        self.assertIsNone(result["processing"]["n_speakers"])
        self.assertEqual(result["segments"][1]["start"], 10.2)
        self.assertNotIn("speaker", result["segments"][1])
        self.assertEqual(result["segments"][1]["provider_speaker"], "1")
        self.assertIn("unresolved_chunk_speaker_mapping", result["processing"]["diarization_warnings"])

    def test_minimax_reconciles_speaker_ids_across_overlapping_chunks(self):
        audio_file = self.source / "speaker-overlap.mp3"
        audio_file.write_bytes(b"audio")
        key_file = self.app_data / "minimax.key"
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_text("sk-test", encoding="utf-8")
        chunk = self.app_data / "chunk.mp3"
        chunk.write_bytes(b"chunk")
        responses = iter([
            {"segments": [{"start": 0, "end": 2, "text": "同一个人继续说", "speaker": "SPEAKER_00"}]},
            {"segments": [{"start": 0, "end": 2, "text": "同一个人继续说", "speaker": "SPEAKER_01"}]},
        ])

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(next(responses)).encode("utf-8")

        transcriber = MiniMaxTranscriber(key_file, "ffmpeg", chunk_seconds=10, overlap_seconds=0.5)
        with patch.object(transcriber, "_split_audio", return_value=[(chunk, 0), (chunk, 1.5)]), \
                patch("plugscribe.transcription.urlopen", return_value=FakeResponse()):
            result = transcriber.transcribe(
                audio_file, task_id="task", content_hash="hash", source_filename=audio_file.name
            )

        self.assertEqual(len(result["segments"]), 1)
        self.assertEqual(result["segments"][0]["speaker"], "SPEAKER_00")

    def test_minimax_does_not_infer_identity_across_silence_cut(self):
        audio_file = self.source / "speaker-silence-cut.mp3"
        audio_file.write_bytes(b"audio")
        key_file = self.app_data / "minimax.key"
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_text("sk-test", encoding="utf-8")
        chunk = self.app_data / "chunk.mp3"
        chunk.write_bytes(b"chunk")
        responses = iter([
            {"segments": [{"start": 0, "end": 2, "text": "前一句", "speaker": "SPEAKER_00"}]},
            {"segments": [{"start": 0, "end": 2, "text": "后一句", "speaker": "SPEAKER_01"}]},
        ])

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(next(responses)).encode("utf-8")

        transcriber = MiniMaxTranscriber(key_file, "ffmpeg", chunk_seconds=10, overlap_seconds=0.5)
        with patch.object(transcriber, "_split_audio", return_value=[(chunk, 0), (chunk, 2.6)]), \
                patch("plugscribe.transcription.urlopen", return_value=FakeResponse()):
            result = transcriber.transcribe(
                audio_file, task_id="task", content_hash="hash", source_filename=audio_file.name
            )

        self.assertEqual([segment.get("speaker") for segment in result["segments"]], ["SPEAKER_00", None])

    def test_overlap_duplicate_merge_keeps_partial_prefix_and_suffix(self):
        merged = _merge_overlap_duplicates([
            Segment(10.0, 12.0, "他发了一个海报之后又有群友说你这个太贵了", speaker="S1"),
            Segment(11.5, 13.5, "海报之后又有群友说你这个太贵了然后我不知道怎么回", speaker="S1"),
        ], max_overlap_seconds=2.1)
        self.assertEqual(len(merged), 1)
        self.assertIn("他发了一个海报", merged[0].text)
        self.assertIn("然后我不知道怎么回", merged[0].text)
        self.assertEqual(merged[0].speaker, "S1")

    def test_exporter_generates_txt_and_srt_with_optional_speakers(self):
        source_file = self.source / "formats.wav"
        source_file.write_bytes(b"audio")
        pipeline = self.make_pipeline(FakeTranscriber())
        pipeline.config = Config(
            source_dir=self.source, output_dir=self.output, app_data_dir=self.app_data,
            model_path=self.config.model_path, stable_window_seconds=0,
            output_formats=frozenset({"markdown", "txt", "srt"}),
            include_timestamps=True, include_speakers=True,
        )
        from plugscribe.util import file_hash
        task = {
            "id": "task", "content_hash": file_hash(source_file), "original_filename": "formats.wav",
            "imported_path": str(source_file), "output_dir": None, "imported_at": "2026-09-13T00:00:00+08:00",
            "discovered_at": "2026-09-13T00:00:00+08:00", "markdown_path": None, "markdown_hash": None,
        }
        transcript = {"text": "甲\n乙", "segments": [
            {"start": 1.25, "end": 2.5, "text": "甲", "speaker": "0"},
            {"start": 2.5, "end": 4, "text": "乙", "speaker": "1"},
        ], "processing": {"engine": "MiniMax"}}
        exported = Exporter(self.output, formats={"markdown", "txt", "srt"}, include_timestamps=True, include_speakers=True).export(task, transcript)
        self.assertIn("说话人 0", Path(exported["txt_path"]).read_text(encoding="utf-8"))
        srt = Path(exported["srt_path"]).read_text(encoding="utf-8")
        self.assertIn("00:00:01,250 --> 00:00:02,500", srt)
        self.assertIn("说话人 1", srt)

    def test_exporter_uses_english_labels_for_english_ui(self):
        source_file = self.source / "formats.wav"
        source_file.write_bytes(b"audio")
        from plugscribe.util import file_hash
        task = {
            "id": "task", "content_hash": file_hash(source_file), "original_filename": "formats.wav",
            "imported_path": str(source_file), "output_dir": None, "imported_at": "2026-09-13T00:00:00+08:00",
            "discovered_at": "2026-09-13T00:00:00+08:00", "markdown_path": None, "markdown_hash": None,
        }
        transcript = {"text": "Hello\nWorld", "segments": [
            {"start": 1.25, "end": 2.5, "text": "Hello", "speaker": "0"},
            {"start": 2.5, "end": 4, "text": "World", "speaker": "1"},
        ], "processing": {"engine": "MiniMax"}}
        exported = Exporter(self.output, formats={"markdown", "txt", "srt"},
                            include_timestamps=True, include_speakers=True, language="en").export(task, transcript)
        markdown = Path(exported["markdown_path"]).read_text(encoding="utf-8")
        self.assertIn("- Source file: `formats.wav`", markdown)
        self.assertIn("- Engine: MiniMax", markdown)
        self.assertIn("- Local audio: [original](original.wav)", markdown)
        self.assertIn("## Transcript", markdown)
        self.assertIn("[00:00:01] Speaker 0 Hello", markdown)
        for chinese in ("原始文件", "转录工具", "本地音频", "逐字稿", "说话人"):
            self.assertNotIn(chinese, markdown)
        txt = Path(exported["txt_path"]).read_text(encoding="utf-8")
        self.assertIn("Speaker 0 Hello", txt)
        self.assertNotIn("说话人", txt)
        srt = Path(exported["srt_path"]).read_text(encoding="utf-8")
        self.assertIn("Speaker 1 World", srt)
        self.assertNotIn("说话人", srt)

    def test_pipeline_export_follows_ui_language(self):
        self.config = Config(
            source_dir=self.source, output_dir=self.output, app_data_dir=self.app_data,
            model_path=self.config.model_path, stable_window_seconds=0,
            retry_backoff_seconds=0, scan_interval_seconds=0.01,
            output_formats=frozenset({"markdown"}), ui_language="en",
        )
        (self.source / "meeting.wav").write_bytes(b"fake wav bytes")
        pipeline = self.make_pipeline()

        pipeline.scan_once()

        task = pipeline.db.list_tasks()[0]
        markdown = Path(task["markdown_path"]).read_text(encoding="utf-8")
        self.assertIn("- Source file: `meeting.wav`", markdown)
        self.assertIn("- Engine: fake", markdown)
        self.assertIn("## Transcript", markdown)
        self.assertNotIn("原始文件", markdown)

    def test_benchmark_separates_text_and_segmentation_metrics(self):
        audio = self.source / "benchmark.mp3"
        audio.write_bytes(b"audio")
        reference_txt = self.root / "reference.txt"
        reference_txt.write_text("文字记录:\n甲 00:00\n你好。\n乙 00:02\n世界。\n", encoding="utf-8")
        reference_srt = self.root / "reference.srt"
        reference_srt.write_text(
            "1\n00:00:00,000 --> 00:00:02,000\n甲: 你好。\n\n"
            "2\n00:00:02,000 --> 00:00:04,000\n乙: 世界。\n", encoding="utf-8"
        )
        hypothesis = self.root / "hypothesis.json"
        hypothesis.write_text(json.dumps({
            "text": "你好。世界。",
            "segments": [
                {"start": 0.2, "end": 1.8, "text": "你好。"},
                {"start": 1.8, "end": 4.1, "text": "世界。"},
            ],
            "processing": {"engine": "whisper.cpp"},
        }, ensure_ascii=False), encoding="utf-8")

        report = run_benchmark(audio, hypothesis, reference_txt, reference_srt)

        self.assertEqual(report["text"]["content_only"]["edit_distance"], 0)
        self.assertEqual(report["segmentation"]["hypothesis_segments"], 2)
        self.assertFalse(report["speakers"]["speaker_information_present"])
        self.assertIn("切片", markdown_report(report))

    def test_silence_aware_chunk_plan_uses_gaps_and_overlap(self):
        gaps = parse_silencedetect("silence_start: 58.0\nsilence_end: 60.0\nsilence_start: 118.0\nsilence_end: 120.0")
        self.assertEqual(gaps, [SilenceGap(58.0, 60.0), SilenceGap(118.0, 120.0)])
        chunks = plan_chunks(180, gaps, target_seconds=60, overlap_seconds=2)
        self.assertEqual(chunks[0].end, 58.0)
        self.assertEqual(chunks[1].start, 56.0)
        self.assertEqual(chunks[1].end, 118.0)
        self.assertEqual(chunks[-1].end, 180.0)
        self.assertTrue(all(chunk.end - chunk.start <= 480 for chunk in chunks))

        fixed_chunks = plan_chunks(150, [], target_seconds=60, overlap_seconds=2)
        self.assertEqual([(chunk.start, chunk.end) for chunk in fixed_chunks], [
            (0.0, 60.0), (58.0, 118.0), (116.0, 150.0),
        ])

    def test_overlap_duplicate_segments_are_merged_without_losing_speaker(self):
        merged = _merge_overlap_duplicates([
            Segment(57.0, 59.0, "这是同一句话。", speaker="S1"),
            Segment(58.0, 60.0, "这是同一句话。", speaker="S1"),
        ])
        self.assertEqual(len(merged), 1)
        self.assertEqual((merged[0].start, merged[0].end), (57.0, 60.0))
        self.assertEqual(merged[0].speaker, "S1")

    def test_minimax_uses_pcm_detection_when_silence_filter_is_unavailable(self):
        audio = self.source / "long-recording.mp3"
        audio.write_bytes(b"audio")
        temporary = self.root / "chunks"
        temporary.mkdir()
        transcriber = MiniMaxTranscriber(
            self.root / "api-key.txt",
            "ffmpeg",
            chunk_seconds=60,
            overlap_seconds=2,
            chunking="silence",
        )
        paths = [
            temporary / "chunk-0000.wav",
            temporary / "chunk-0001.wav",
            temporary / "chunk-0002.wav",
        ]
        with patch.object(transcriber, "_executable", return_value="/bundled/ffmpeg"), \
             patch("plugscribe.chunking.probe_duration", return_value=120), \
             patch(
                 "plugscribe.chunking.detect_silences",
                 side_effect=SilenceDetectionUnavailable("silencedetect unavailable"),
             ), \
             patch("plugscribe.chunking.detect_pcm_silences", return_value=[]) as fallback, \
             patch("plugscribe.chunking.extract_chunks", return_value=paths) as extract:
            result = transcriber._split_audio(audio, temporary)

        self.assertEqual(result, list(zip(paths, (0.0, 58.0, 116.0))))
        fallback.assert_called_once()
        planned = extract.call_args.args[2]
        self.assertEqual([(chunk.start, chunk.end) for chunk in planned], [
            (0.0, 60.0),
            (58.0, 118.0),
            (116.0, 120.0),
        ])


if __name__ == "__main__":
    unittest.main()
