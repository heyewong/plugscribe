from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from plugscribe.config import Config
from plugscribe.pipeline import Pipeline
from plugscribe.ui import build_snapshot


class UITests(unittest.TestCase):
    def test_snapshot_contains_files_and_task_result_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            audio = source / "memo.mp3"
            audio.write_bytes(b"audio")
            config = Config(
                source_dir=source,
                output_dir=root / "output",
                app_data_dir=root / "app-data",
                model_path=root / "model.bin",
                stable_window_seconds=0,
                retry_backoff_seconds=0,
                scan_interval_seconds=1,
            )

            class FakeTranscriber:
                def transcribe(self, audio_path, *, task_id, content_hash, source_filename):
                    return {
                        "content_hash": content_hash,
                        "text": "界面测试",
                        "segments": [{"start": 0, "end": 1, "text": "界面测试"}],
                        "processing": {"engine": "fake", "model": "test", "language": "zh"},
                    }

            pipeline = Pipeline(config, transcriber=FakeTranscriber())
            pipeline.scan_once()
            snapshot = build_snapshot(config, pipeline.db)

            self.assertTrue(snapshot["device"]["connected"])
            self.assertEqual(snapshot["summary"]["completed"], 1)
            self.assertEqual(snapshot["files"][0]["stage"], "completed")
            self.assertEqual(snapshot["tasks"][0]["stage_label"], "已完成")


if __name__ == "__main__":
    unittest.main()
