from __future__ import annotations

import contextlib
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples" / "hooks" / "obsidian_inbox_sink.py"
LIBRARY = "v_0123456789"
KEY = "a" * 64
REF = f"ps:{LIBRARY}:{KEY}"


@contextlib.contextmanager
def detail_server(detail: dict):
    paths: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            paths.append(self.path)
            body = json.dumps(detail, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, paths
    finally:
        server.shutdown()
        server.server_close()
        thread.join(1)


def detail_for() -> dict:
    return {
        "library_id": LIBRARY,
        "recording_key": KEY,
        "ref": REF,
        "permalink": f"http://plugscribe.internal/v/{LIBRARY}/r/{KEY}",
        "topic_title": "测试录音：供应链复盘",
        "recorded_at": "2026-12-22T09:30:00+08:00",
        "duration_seconds": 125.0,
        "transcript_revision": "rev-1",
        "transcript_hash": "rev-1",
        "preview": {
            "text": "你好，这是测试。",
            "transcript_segments": [
                {"start": 1, "end": 2, "text": "你好。", "speaker": "S1"},
                {"start": 2, "end": 4, "text": "这是测试。", "speaker": "S2"},
            ],
            "speaker_names": {"S1": "张三"},
            "processing": {"engine": "local", "model": "whisper-test", "provider": "local"},
        },
    }


def run_sink(event: dict, inbox: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--vault-inbox", str(inbox), "--author", "河公子", *extra],
        input=json.dumps(event, ensure_ascii=False),
        text=True,
        capture_output=True,
        timeout=15,
    )


class ObsidianInboxSinkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.inbox = self.root / "vault" / "Inbox"
        self.detail = detail_for()
        self.server_context = detail_server(self.detail)
        self.server, self.paths = self.server_context.__enter__()
        self.event = {
            "event": "transcription.completed",
            "event_id": "evt_" + "1" * 32,
            "occurred_at": "2026-12-23T00:58:00+08:00",
            "api_base_url": f"http://127.0.0.1:{self.server.server_port}",
            "data": {
                "library_id": LIBRARY,
                "recording_key": KEY,
                "ref": REF,
                "permalink": f"http://plugscribe.internal/v/{LIBRARY}/r/{KEY}",
                "transcript_revision": "rev-1",
            },
        }

    def tearDown(self):
        self.server_context.__exit__(None, None, None)
        self.temp.cleanup()

    def test_card_frontmatter_and_body_contract(self):
        result = run_sink(self.event, self.inbox)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("wrote: "))
        files = list(self.inbox.glob("*.md"))
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        self.assertEqual(text.count("\n---\n"), 1)
        uid = "n_" + hashlib.sha256(REF.encode("utf-8")).hexdigest()[:12]
        self.assertIn(f'uid: "{uid}"\n', text)
        self.assertIn("id: TRN-20261222T0930\n", text)
        self.assertIn('  - "[[Transcription]]"\n', text)
        self.assertIn('title: "测试录音：供应链复盘"\n', text)
        self.assertIn("meeting_date: 2026-12-22 09:30（录音 2 分 5 秒）\n", text)
        self.assertIn(f'source_ref: "{REF}"\n', text)
        self.assertIn(
            f'source_permalink: "http://plugscribe.internal/v/{LIBRARY}/r/{KEY}"\n', text
        )
        self.assertIn('transcript_revision: "rev-1"\n', text)
        self.assertIn("immutable: true\n", text)
        self.assertIn("tags: [domain/录音转写]\n", text)
        self.assertIn("aliases: []\n", text)
        self.assertIn("author: \"河公子\"\n", text)
        self.assertIn("provenance: 自动转写；说话人标签为 ASR 自动标注\n", text)
        self.assertIn("> [!info] 原始录音溯源\n", text)
        self.assertIn(
            f"> [《测试录音：供应链复盘》 — PlugScribe](http://plugscribe.internal/v/{LIBRARY}/r/{KEY})\n",
            text,
        )
        self.assertIn("## 逐字稿\n", text)
        self.assertIn("[00:00:01] **张三**：你好。", text)
        self.assertIn("[00:00:02] **说话人 2**：这是测试。", text)
        self.assertNotIn("## 摘要\n", text)
        self.assertIn(f"/api/v1/libraries/{LIBRARY}/recordings/{KEY}", self.paths[0])

    def test_second_run_with_same_source_ref_is_a_zero_exit_skip(self):
        first = run_sink(self.event, self.inbox)
        self.assertEqual(first.returncode, 0, first.stderr)
        path = next(self.inbox.glob("*.md"))
        before = path.read_bytes()
        calls_before = len(self.paths)

        second = run_sink(self.event, self.inbox)

        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout.strip(), "skip: already exists")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(len(list(self.inbox.glob("*.md"))), 1)
        self.assertEqual(len(self.paths), calls_before)  # skip happens before any API call

    def test_update_transcript_changes_only_revision_marker(self):
        first = run_sink(self.event, self.inbox)
        self.assertEqual(first.returncode, 0, first.stderr)
        path = next(self.inbox.glob("*.md"))
        path.write_text(path.read_text(encoding="utf-8") + "\n手工批注，必须保留。\n", encoding="utf-8")

        same = run_sink(self.event, self.inbox, "--update-transcript")
        self.assertEqual(same.returncode, 0, same.stderr)
        self.assertEqual(same.stdout.strip(), "skip: already exists")

        self.detail["transcript_revision"] = "rev-2"
        self.detail["transcript_hash"] = "rev-2"

        updated = run_sink(self.event, self.inbox, "--update-transcript")
        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertTrue(updated.stdout.startswith("updated: "))
        text = path.read_text(encoding="utf-8")
        self.assertIn('transcript_revision: "rev-2"\n', text)
        self.assertIn("手工批注，必须保留。", text)
        self.assertIn("## 逐字稿", text)

        again = run_sink(self.event, self.inbox, "--update-transcript")
        self.assertEqual(again.stdout.strip(), "skip: already exists")
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_force_overwrite_is_explicit(self):
        first = run_sink(self.event, self.inbox)
        self.assertEqual(first.returncode, 0, first.stderr)
        path = next(self.inbox.glob("*.md"))
        path.write_text(path.read_text(encoding="utf-8") + "手工批注", encoding="utf-8")
        forced = run_sink(self.event, self.inbox, "--force-overwrite")
        self.assertEqual(forced.returncode, 0, forced.stderr)
        self.assertTrue(forced.stdout.startswith("wrote: "))
        self.assertIn(f'source_ref: "{REF}"', path.read_text(encoding="utf-8"))
        self.assertNotIn("手工批注", path.read_text(encoding="utf-8"))

    def test_summary_section_is_optional(self):
        self.detail["summary"] = "这是 AI 摘要。"
        result = run_sink(self.event, self.inbox)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = next(self.inbox.glob("*.md")).read_text(encoding="utf-8")
        self.assertIn("## 摘要\n\n这是 AI 摘要。", text)


if __name__ == "__main__":
    unittest.main()
