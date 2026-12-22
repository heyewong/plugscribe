from __future__ import annotations

import contextlib
import json
import re
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from plugscribe.app import AppService
from plugscribe.config import Config, EventHookConfig
from plugscribe.credentials import MemoryCredentialStore
from plugscribe.event_hook import (
    EventHookDispatcher,
    EventHookValidationError,
    build_transcription_completed_payload,
    validate_webhook_url,
)
from plugscribe.pipeline import Pipeline
from plugscribe.recordings import RecordingService


class FakeTranscriber:
    def __init__(self, *, speech: bool = True):
        self.speech = speech

    def transcribe(self, audio_path, *, task_id, content_hash, source_filename):
        text = "这是测试录音。" if self.speech else ""
        return {
            "schema_version": 1,
            "task_id": task_id,
            "content_hash": content_hash,
            "source_filename": source_filename,
            "text": text,
            "segments": [{"start": 1.2, "end": 3.4, "text": text}] if self.speech else [],
            "processing": {"engine": "fake", "model": "test", "language": "zh"},
        }


@contextlib.contextmanager
def webhook_server(*, status: int = 204, delay: float = 0.0):
    received: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                received.append(json.loads(raw.decode("utf-8")))
            except ValueError:
                received.append({"unparsed": raw.decode("utf-8", "replace")})
            if delay:
                time.sleep(delay)
            try:
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, received
    finally:
        server.shutdown()
        server.server_close()
        thread.join(1)


class EventHookConfigTests(unittest.TestCase):
    def test_defaults_are_disabled_and_round_trip(self):
        config = Config(
            source_dir=Path("/tmp/source"),
            output_dir=Path("/tmp/output"),
            app_data_dir=Path("/tmp/app-data"),
            model_path=Path("/tmp/model.bin"),
        )
        self.assertFalse(config.event_hook.enabled)
        self.assertEqual(config.event_hook.events, ("transcription.completed",))
        self.assertEqual(config.event_hook.timeout_seconds, 5.0)
        self.assertEqual(Config.from_dict(config.to_dict()).event_hook, config.event_hook)
        values = config.to_dict()["event_hook"]
        self.assertEqual(values["webhook_url"], "")
        self.assertEqual(values["command"], [])

    def test_command_must_be_a_string_list_and_timeout_must_be_positive(self):
        with self.assertRaises(ValueError):
            EventHookConfig.from_dict({"command": "python3 script.py"})
        with self.assertRaises(ValueError):
            EventHookConfig.from_dict({"timeout_seconds": 0})
        with self.assertRaises(ValueError):
            EventHookConfig.from_dict({"command": ["python3", 1]})
        hook = EventHookConfig.from_dict({
            "enabled": True,
            "events": ["transcription.completed"],
            "webhook_url": "http://127.0.0.1:8765/hook",
            "command": ["python3", "sink.py"],
            "timeout_seconds": 1.5,
            "allow_remote_webhook": True,
        })
        self.assertTrue(hook.enabled)
        self.assertEqual(hook.command, ("python3", "sink.py"))
        self.assertEqual(hook.timeout_seconds, 1.5)
        self.assertTrue(hook.allow_remote_webhook)

    def test_plain_http_remote_target_requires_explicit_allowance(self):
        with self.assertRaises(EventHookValidationError):
            validate_webhook_url("http://example.com/hook")
        self.assertEqual(
            validate_webhook_url("http://example.com/hook", allow_remote=True),
            "http://example.com/hook",
        )
        self.assertEqual(validate_webhook_url("http://127.0.0.1:8765/hook"), "http://127.0.0.1:8765/hook")
        self.assertEqual(validate_webhook_url("http://localhost:8765/hook"), "http://localhost:8765/hook")
        self.assertEqual(validate_webhook_url("http://[::1]:8765/hook"), "http://[::1]:8765/hook")
        self.assertEqual(validate_webhook_url("https://example.com/hook"), "https://example.com/hook")
        with self.assertRaises(EventHookValidationError):
            validate_webhook_url("ftp://127.0.0.1/hook")


class EventHookPayloadTests(unittest.TestCase):
    def test_thin_payload_shape_and_server_owned_links(self):
        key = "a" * 64
        library = "v_0123456789"
        payload = build_transcription_completed_payload(
            library_id=library,
            recording_key=key,
            transcript_revision="revision-hash",
            api_base_url="http://127.0.0.1:9999/",
            event_id="evt_" + "1" * 32,
            occurred_at="2026-12-23T00:58:00+08:00",
        )
        self.assertEqual(payload["event"], "transcription.completed")
        self.assertEqual(payload["event_id"], "evt_" + "1" * 32)
        self.assertEqual(payload["api_base_url"], "http://127.0.0.1:9999")
        self.assertEqual(set(payload), {"event", "event_id", "occurred_at", "api_base_url", "data"})
        self.assertEqual(set(payload["data"]), {
            "library_id", "recording_key", "ref", "permalink", "transcript_revision",
        })
        self.assertEqual(payload["data"]["ref"], f"ps:{library}:{key}")
        self.assertEqual(
            payload["data"]["permalink"],
            f"http://plugscribe.internal/v/{library}/r/{key}",
        )
        self.assertEqual(payload["data"]["transcript_revision"], "revision-hash")
        self.assertNotIn("text", json.dumps(payload).lower())
        # Generated ids and timestamps satisfy the same contract.
        generated = build_transcription_completed_payload(
            library_id=library, recording_key=key, transcript_revision=None, api_base_url="http://127.0.0.1:8765"
        )
        self.assertRegex(generated["event_id"], r"^evt_[0-9a-f]{32}$")
        datetime.fromisoformat(generated["occurred_at"])


class EventHookDispatcherTests(unittest.TestCase):
    def test_disabled_hook_makes_no_call(self):
        called = []

        def should_not_run(*args, **kwargs):
            called.append(args)
            raise AssertionError("disabled hook was called")

        config = EventHookConfig(enabled=False, command=("python3", "sink.py"))
        dispatcher = EventHookDispatcher(config, api_base_url="http://127.0.0.1:8765")
        with patch("plugscribe.event_hook.subprocess.run", side_effect=should_not_run):
            self.assertFalse(dispatcher.emit(
                "transcription.completed",
                library_id="v_0123456789",
                recording_key="a" * 64,
            ))
        self.assertEqual(called, [])
        self.assertIsNone(dispatcher._worker)
        dispatcher.close()

    def test_event_filter_and_missing_target_are_noops(self):
        dispatcher = EventHookDispatcher(
            EventHookConfig(enabled=True, events=("some.other.event",), command=("true",)),
            api_base_url="http://127.0.0.1:8765",
        )
        self.assertFalse(dispatcher.emit(
            "transcription.completed",
            library_id="v_0123456789",
            recording_key="a" * 64,
        ))
        self.assertIsNone(dispatcher._worker)
        dispatcher.close()
        dispatcher = EventHookDispatcher(EventHookConfig(enabled=True), api_base_url="http://127.0.0.1:8765")
        with self.assertLogs("plugscribe.event_hook", level="WARNING") as logs:
            self.assertFalse(dispatcher.emit(
                "transcription.completed",
                library_id="v_0123456789",
                recording_key="a" * 64,
            ))
        self.assertIn("event_hook.no_target", logs.output[0])
        dispatcher.close()

    def test_remote_plain_http_webhook_is_blocked_before_network(self):
        dispatcher = EventHookDispatcher(
            EventHookConfig(
                enabled=True,
                webhook_url="http://example.com/hook",
                command=(),
                timeout_seconds=1,
            ),
            api_base_url="http://127.0.0.1:8765",
        )
        with patch("plugscribe.event_hook.post_event_webhook") as post, \
                self.assertLogs("plugscribe.event_hook", level="WARNING") as logs:
            self.assertTrue(dispatcher.emit(
                "transcription.completed",
                library_id="v_0123456789",
                recording_key="a" * 64,
            ))
            self.assertTrue(dispatcher.wait_until_idle(2))
        post.assert_not_called()
        self.assertIn("event_hook.webhook_failed", logs.output[0])
        self.assertIn("allow_remote_webhook", logs.output[0])
        dispatcher.close()

    def test_remote_http_is_allowed_only_when_configured(self):
        dispatcher = EventHookDispatcher(
            EventHookConfig(
                enabled=True,
                webhook_url="http://example.com/hook",
                allow_remote_webhook=True,
                timeout_seconds=1,
            ),
            api_base_url="http://127.0.0.1:8765",
        )
        with patch("plugscribe.event_hook.post_event_webhook") as post:
            dispatcher.emit(
                "transcription.completed",
                library_id="v_0123456789",
                recording_key="a" * 64,
            )
            self.assertTrue(dispatcher.wait_until_idle(2))
        post.assert_called_once()
        self.assertEqual(post.call_args.args[0], "http://example.com/hook")
        dispatcher.close()

    def test_command_receives_thin_json_on_stdin_without_shell(self):
        with tempfile.TemporaryDirectory() as directory:
            capture = Path(directory) / "event.json"
            script = (
                "import pathlib,sys; "
                "pathlib.Path(sys.argv[1]).write_text(sys.stdin.read(), encoding='utf-8')"
            )
            dispatcher = EventHookDispatcher(
                EventHookConfig(
                    enabled=True,
                    command=(sys.executable, "-c", script, str(capture)),
                    timeout_seconds=2,
                ),
                api_base_url="http://127.0.0.1:8765",
            )
            dispatcher.emit(
                "transcription.completed",
                library_id="v_0123456789",
                recording_key="a" * 64,
                transcript_revision="rev-1",
            )
            self.assertTrue(dispatcher.wait_until_idle(3))
            dispatcher.close()
            payload = json.loads(capture.read_text(encoding="utf-8"))
            self.assertEqual(payload["data"]["ref"], "ps:v_0123456789:" + "a" * 64)
            self.assertNotIn("text", payload["data"])

    def test_emit_returns_before_slow_delivery_finishes(self):
        with tempfile.TemporaryDirectory() as directory:
            capture = Path(directory) / "event.json"
            script = "import sys,time; time.sleep(0.5); open(sys.argv[1],'w').write(sys.stdin.read())"
            dispatcher = EventHookDispatcher(
                EventHookConfig(
                    enabled=True,
                    command=(sys.executable, "-c", script, str(capture)),
                    timeout_seconds=2,
                ),
                api_base_url="http://127.0.0.1:8765",
            )
            started = time.monotonic()
            self.assertTrue(dispatcher.emit(
                "transcription.completed",
                library_id="v_0123456789",
                recording_key="a" * 64,
            ))
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 0.3)
            self.assertTrue(dispatcher.wait_until_idle(2))
            dispatcher.close()
            self.assertTrue(capture.exists())


class EventHookPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.base_config = Config(
            source_dir=self.source,
            output_dir=self.root / "output",
            app_data_dir=self.root / "app-data",
            model_path=self.root / "model.bin",
            stable_window_seconds=0,
            retry_backoff_seconds=0,
            scan_interval_seconds=0.01,
        )
        self.pipelines: list[Pipeline] = []

    def tearDown(self):
        for pipeline in self.pipelines:
            pipeline.event_hook.close(0.2)
        self.temp.cleanup()

    def make_pipeline(self, event_hook: EventHookConfig, transcriber=None) -> Pipeline:
        pipeline = Pipeline(
            replace(self.base_config, event_hook=event_hook),
            transcriber=transcriber or FakeTranscriber(),
        )
        self.pipelines.append(pipeline)
        return pipeline

    def test_completed_transcription_emits_one_thin_event_and_is_idempotent(self):
        with webhook_server() as (server, received):
            pipeline = self.make_pipeline(EventHookConfig(
                enabled=True,
                webhook_url=f"http://127.0.0.1:{server.server_port}/hook",
                timeout_seconds=2,
            ))
            pipeline.api_base_url = "http://127.0.0.1:43210"
            (self.source / "meeting.wav").write_bytes(b"audio bytes")

            result = pipeline.scan_once()
            self.assertEqual(result["actions"][0]["action"], "processed")
            self.assertTrue(pipeline.event_hook.wait_until_idle(3))
            self.assertEqual(len(received), 1)
            payload = received[0]
            self.assertEqual(payload["event"], "transcription.completed")
            self.assertRegex(payload["event_id"], r"^evt_[0-9a-f]{32}$")
            self.assertEqual(payload["api_base_url"], "http://127.0.0.1:43210")
            self.assertEqual(set(payload["data"]), {
                "library_id", "recording_key", "ref", "permalink", "transcript_revision",
            })
            task = pipeline.db.list_tasks()[0]
            library_id = pipeline.db.get_state("library_id")
            self.assertEqual(payload["data"]["library_id"], library_id)
            self.assertEqual(payload["data"]["recording_key"], task["content_hash"])
            self.assertEqual(payload["data"]["ref"], f"ps:{library_id}:{task['content_hash']}")
            self.assertEqual(
                payload["data"]["permalink"],
                f"http://plugscribe.internal/v/{library_id}/r/{task['content_hash']}",
            )
            self.assertEqual(payload["data"]["transcript_revision"], task["transcript_hash"])
            self.assertNotIn("这是测试录音", json.dumps(payload, ensure_ascii=False))
            detail = RecordingService(pipeline.db).get(task["id"])
            self.assertEqual(detail["transcript_revision"], task["transcript_hash"])

            # Re-scanning the same source is a duplicate import and emits no event.
            pipeline.scan_once()
            self.assertTrue(pipeline.event_hook.wait_until_idle(1))
            self.assertEqual(len(received), 1)

    def test_no_speech_completion_does_not_emit_completed_event(self):
        with webhook_server() as (server, received):
            pipeline = self.make_pipeline(
                EventHookConfig(enabled=True, webhook_url=f"http://127.0.0.1:{server.server_port}/hook"),
                transcriber=FakeTranscriber(speech=False),
            )
            (self.source / "silence.wav").write_bytes(b"silent audio")
            pipeline.scan_once()
            self.assertTrue(pipeline.event_hook.wait_until_idle(2))
            self.assertEqual(pipeline.db.list_tasks()[0]["stage"], "no_speech")
            self.assertEqual(received, [])

    def test_webhook_500_does_not_change_completed_task_state(self):
        with webhook_server(status=500) as (server, received):
            pipeline = self.make_pipeline(EventHookConfig(
                enabled=True,
                webhook_url=f"http://127.0.0.1:{server.server_port}/hook",
                timeout_seconds=1,
            ))
            (self.source / "meeting.wav").write_bytes(b"audio bytes")
            with self.assertLogs("plugscribe.event_hook", level="WARNING") as logs:
                result = pipeline.scan_once()
                self.assertTrue(pipeline.event_hook.wait_until_idle(3))
            self.assertEqual(result["actions"][0]["action"], "processed")
            task = pipeline.db.list_tasks()[0]
            self.assertEqual((task["stage"], task["status"]), ("completed", "succeeded"))
            self.assertEqual(len(received), 1)
            self.assertIn("event_hook.webhook_failed", logs.output[0])

    def test_webhook_timeout_is_async_and_does_not_change_task_state(self):
        with webhook_server(delay=1.0) as (server, received):
            pipeline = self.make_pipeline(EventHookConfig(
                enabled=True,
                webhook_url=f"http://127.0.0.1:{server.server_port}/hook",
                timeout_seconds=0.2,
            ))
            (self.source / "meeting.wav").write_bytes(b"audio bytes")
            started = time.monotonic()
            with self.assertLogs("plugscribe.event_hook", level="WARNING") as logs:
                pipeline.scan_once()
                elapsed = time.monotonic() - started
                self.assertTrue(pipeline.event_hook.wait_until_idle(2))
            self.assertLess(elapsed, 0.7)
            task = pipeline.db.list_tasks()[0]
            self.assertEqual((task["stage"], task["status"]), ("completed", "succeeded"))
            self.assertIn("timeout after 0.2s", logs.output[0])
            self.assertEqual(len(received), 1)

    def test_event_hook_emission_does_not_raise_back_into_pipeline(self):
        pipeline = self.make_pipeline(EventHookConfig(
            enabled=True,
            command=(sys.executable, "-c", "raise SystemExit(3)"),
            timeout_seconds=1,
        ))
        (self.source / "meeting.wav").write_bytes(b"audio bytes")
        result = pipeline.scan_once()
        self.assertEqual(result["actions"][0]["action"], "processed")
        self.assertTrue(pipeline.event_hook.wait_until_idle(2))
        task = pipeline.db.list_tasks()[0]
        self.assertEqual((task["stage"], task["status"]), ("completed", "succeeded"))

    def test_dashboard_url_is_propagated_to_pipeline_api_base_url(self):
        service = AppService(
            self.root / "config.json",
            initial_config=self.base_config,
            pipeline_factory=lambda value: Pipeline(value, transcriber=FakeTranscriber()),
            credential_store=MemoryCredentialStore(),
            notifier=lambda *_args: None,
        )
        self.assertEqual(service._pipeline.api_base_url, "http://127.0.0.1:8765")
        service.set_dashboard_url("http://127.0.0.1:54321/")
        self.assertEqual(service._pipeline.api_base_url, "http://127.0.0.1:54321")
        service.stop()


if __name__ == "__main__":
    unittest.main()
