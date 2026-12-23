from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from plugscribe.config import Config
from plugscribe.pipeline import Pipeline
from plugscribe.ui import PAGE, SETUP_PAGE, STATIC_DIR, build_snapshot


class UITests(unittest.TestCase):
    def test_service_settings_are_mutually_exclusive_and_advanced_chunking_is_collapsed(self):
        for page in (PAGE, SETUP_PAGE):
            self.assertIn("MiniMax 官方 API", page)
            self.assertIn("私有 stt-hub（WhisperX）", page)
            self.assertNotIn('id="minimax_endpoint_profile"', page)
            self.assertEqual(page.count('id="minimax_chunking"'), 1)
            self.assertEqual(page.count('id="stt_hub_chunking"'), 1)
            self.assertIn('class="provider-advanced provider-minimax"', page)
            self.assertIn('class="provider-advanced provider-stt-hub"', page)
            self.assertIn('id="stt_hub_api_key_file"', page)
            self.assertIn("stt-hub Token 文件", page)
            self.assertIn("stt-hub-only", page)
            self.assertIn("provider-advanced').forEach", page)
            self.assertNotIn('provider-advanced provider-minimax" open', page)
            self.assertNotIn('provider-advanced provider-stt-hub" open', page)
            self.assertIn("const remote=p!=='local'", page)
            self.assertIn('minimax-balance-link', page)
            self.assertIn('https://platform.minimaxi.com/user-center/payment/balance', page)
            self.assertIn('minimax-official-only', page)
            self.assertLess(page.find('id="transcription_provider"'), page.find('class="provider-advanced provider-minimax"'))

        self.assertLess(PAGE.find('class="provider-advanced provider-minimax"'), PAGE.find('settings-heading"><strong>输出与内容'))
        self.assertLess(SETUP_PAGE.find('class="provider-advanced provider-minimax"'), SETUP_PAGE.find('id="format_markdown"'))
        self.assertLess(PAGE.find('class="provider-advanced provider-minimax"'), PAGE.find('id="language"'))
        self.assertLess(SETUP_PAGE.find('class="provider-advanced provider-minimax"'), SETUP_PAGE.find('id="language"'))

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

    def test_built_settings_page_has_event_hook_and_mcp_sections(self):
        assets = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (STATIC_DIR / "assets").glob("*.js")
        )
        self.assertIn("事件钩子", assets)
        self.assertIn("启用 MCP Server", assets)
        self.assertIn("加入当前录音库", assets)
        self.assertIn("mcpServers", assets)

    def test_about_channel_switch_is_a_direct_toggle(self):
        source = (Path(__file__).resolve().parents[1] / "frontend/src/pages/about-page.tsx").read_text(encoding="utf-8")
        self.assertIn('postAction("/api/actions/update-channel"', source)
        self.assertNotIn("window.confirm", source)


if __name__ == "__main__":
    unittest.main()
