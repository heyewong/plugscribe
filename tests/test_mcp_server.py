from __future__ import annotations

import hashlib
import http.client
import io
import json
import socket
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from plugscribe.app import AppService
from plugscribe.config import Config, McpConfig
from plugscribe.credentials import MemoryCredentialStore
from plugscribe.mcp_server import McpServer, McpStartupError, read_local_library_id
from plugscribe.pipeline import Pipeline
from plugscribe.recordings import RecordingService
from plugscribe.ui import create_server
from plugscribe import runtime_endpoint


def _add_recording(db, root: Path, *, suffix: str, title: str, recorded_at: str,
                   segments: list[dict], text: str) -> dict:
    content_hash = hashlib.sha256(suffix.encode("utf-8")).hexdigest()
    task_id = hashlib.sha256(("task-" + suffix).encode("utf-8")).hexdigest()[:32]
    result_path = root / f"{suffix}-result.json"
    result_path.write_text(json.dumps({"text": text, "segments": segments}, ensure_ascii=False), encoding="utf-8")
    db.create_task({
        "id": task_id,
        "content_hash": content_hash,
        "original_filename": f"{suffix}.mp3",
        "source_path": f"/SHOULD_NOT_LEAK/{suffix}.mp3",
        "source_size": 1,
        "source_mtime_ns": 1,
        "source_mtime": recorded_at,
        "discovered_at": recorded_at,
        "imported_at": recorded_at,
        "result_path": str(result_path),
        "transcript_hash": f"rev-{suffix}",
        "stage": "completed",
        "status": "succeeded",
        "created_at": recorded_at,
        "updated_at": recorded_at,
    })
    db.upsert_title(task_id, {"title": title, "source": "manual", "status": "succeeded"})
    return {"id": task_id, "content_hash": content_hash, "segments": segments, "text": text}


class FakeApiClient:
    def __init__(self, *, library_id: str = "v_0123456789", detail: dict | None = None):
        self.calls: list[tuple[str, dict | None]] = []
        self.library_id = library_id
        self.detail = detail or {}
        self.search_payload = {
            "library_id": library_id,
            "query": "库存",
            "total": 1,
            "limit": 10,
            "offset": 0,
            "items": [{
                "library_id": library_id,
                "recording_key": "a" * 64,
                "ref": f"ps:{library_id}:{'a' * 64}",
                "title": "供应链复盘",
                "recorded_at": "2026-12-22T09:30:00+08:00",
                "duration_seconds": 1200.0,
                "permalink": f"http://plugscribe.internal/v/{library_id}/r/{'a' * 64}",
                "transcript_revision": "rev-1",
                "snippet": "库存管理是重点",
                "matched_segments": [{
                    "start_ms": 12300,
                    "end_ms": 15000,
                    "quote": "库存管理是重点",
                    "permalink": f"http://plugscribe.internal/v/{library_id}/r/{'a' * 64}?t=12.3&end=15",
                }],
            }],
        }

    def get_json(self, path: str, params: dict | None = None):
        self.calls.append((path, params))
        if path == "/api/v1/libraries":
            return {"items": [
                {"library_id": self.library_id, "display_name": "PlugScribe 录音库", "recording_count": 3},
                {"library_id": "v_0000000000", "display_name": "另一个库", "recording_count": 99},
            ]}
        if path.endswith("/recordings"):
            return self.search_payload
        if "/recordings/" in path:
            return self.detail
        raise AssertionError(f"unexpected path: {path}")


def _config(tmp: Path, *, mcp: McpConfig | None = None) -> Config:
    return Config(
        source_dir=tmp / "source",
        output_dir=tmp / "output",
        app_data_dir=tmp / "app-data",
        model_path=tmp / "model.bin",
        mcp=mcp or McpConfig(),
    )


class McpConfigTests(unittest.TestCase):
    def test_default_off_and_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            config = _config(Path(directory))
        self.assertFalse(config.mcp.enabled)
        self.assertEqual(config.mcp.allowed_library_ids, ())
        self.assertEqual(config.mcp.api_base_url, "http://127.0.0.1:8765")
        self.assertEqual(config.mcp.max_transcript_chars, 20000)
        self.assertEqual(Config.from_dict(config.to_dict()).mcp, config.mcp)
        self.assertIn("mcp", config.to_dict())

    def test_mcp_validation(self):
        with self.assertRaises(ValueError):
            McpConfig.from_dict({"enabled": True, "allowed_library_ids": ["not-a-library"]})
        with self.assertRaises(ValueError):
            McpConfig.from_dict({"api_base_url": "ftp://127.0.0.1:8765"})
        with self.assertRaises(ValueError):
            McpConfig.from_dict({"max_transcript_chars": 0})
        config = McpConfig.from_dict({
            "enabled": True,
            "allowed_library_ids": ["v_0123456789", "v_0123456789"],
            "api_base_url": "http://127.0.0.1:9000/",
            "max_transcript_chars": 1500,
        })
        self.assertTrue(config.enabled)
        self.assertEqual(config.allowed_library_ids, ("v_0123456789",))
        self.assertEqual(config.api_base_url, "http://127.0.0.1:9000")
        self.assertEqual(config.max_transcript_chars, 1500)

    def test_main_refuses_disabled_mcp_and_missing_local_library_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = _config(root)
            config_path = root / "config.json"
            config_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
            from plugscribe.mcp_server import main

            error = io.StringIO()
            from contextlib import redirect_stderr
            with redirect_stderr(error):
                code = main(["--config", str(config_path)])
            self.assertNotEqual(code, 0)
            self.assertIn("disabled", error.getvalue())

            enabled = replace(config, mcp=McpConfig(enabled=True, allowed_library_ids=("v_0123456789",)))
            config_path.write_text(json.dumps(enabled.to_dict()), encoding="utf-8")
            with redirect_stderr(error):
                code = main(["--config", str(config_path)])
            self.assertNotEqual(code, 0)
            self.assertIn("library.json", error.getvalue())
            with self.assertRaises(McpStartupError):
                read_local_library_id(root / "app-data")
            (root / "app-data").mkdir()
            (root / "app-data" / "library.json").write_text(
                json.dumps({"library_id": "v_0123456789"}), encoding="utf-8"
            )
            self.assertEqual(read_local_library_id(root / "app-data"), "v_0123456789")


class McpProtocolTests(unittest.TestCase):
    def setUp(self):
        self.library_id = "v_0123456789"
        self.config = _config(Path("/tmp"), mcp=McpConfig(
            enabled=True, allowed_library_ids=(self.library_id,), max_transcript_chars=20000
        ))
        self.server = McpServer(self.config, local_library_id=self.library_id, api_client=FakeApiClient())

    def test_initialize_then_tools_list_and_tools_call_over_stdio(self):
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0"},
            }},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "list_libraries", "arguments": {},
            }},
        ]
        source = io.StringIO("\n".join(json.dumps(item) for item in requests) + "\n")
        sink = io.StringIO()
        self.server.serve(source, sink)
        responses = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual([item["id"] for item in responses], [1, 2, 3])
        init = responses[0]["result"]
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertIn("tools", init["capabilities"])
        self.assertEqual(init["serverInfo"]["name"], "plugscribe-mcp")
        names = {tool["name"] for tool in responses[1]["result"]["tools"]}
        self.assertEqual(names, {"list_libraries", "search_recordings", "get_recording", "get_transcript"})
        listed = responses[2]["result"]
        self.assertFalse(listed["isError"])
        self.assertIn("structuredContent", listed)
        self.assertEqual([x["library_id"] for x in listed["structuredContent"]["libraries"]], [self.library_id])
        self.assertIn("text", listed["content"][0])

    def test_unknown_method_returns_jsonrpc_error(self):
        response = self.server.handle_request({"jsonrpc": "2.0", "id": 9, "method": "no/such/method"})
        self.assertEqual(response["error"]["code"], -32601)

    def test_search_recordings_keeps_time_anchored_permalink_and_no_full_text(self):
        response = self.server.tool_definitions()
        self.assertEqual(len(response), 4)
        result = self.server.call_tool("search_recordings", {"library_id": self.library_id, "query": "库存"})
        self.assertFalse(result["isError"])
        item = result["structuredContent"]["items"][0]
        self.assertEqual(item["ref"], f"ps:{self.library_id}:{'a' * 64}")
        self.assertIn("permalink", item)
        segment = item["matched_segments"][0]
        self.assertEqual(segment["start_ms"], 12300)
        self.assertTrue(segment["permalink"].endswith("?t=12.3&end=15"))
        self.assertNotIn("preview", item)
        self.assertNotIn("transcript", item)
        self.assertNotIn("imported_path", json.dumps(result))

    def test_unallowed_library_is_rejected_for_all_read_tools(self):
        other = "v_0000000000"
        ref = f"ps:{other}:{'b' * 64}"
        for name, args in (
            ("search_recordings", {"library_id": other}),
            ("get_recording", {"ref": ref}),
            ("get_transcript", {"ref": ref}),
        ):
            with self.subTest(name=name):
                result = self.server.call_tool(name, args)
                self.assertTrue(result["isError"])
                self.assertEqual(result["structuredContent"]["error"]["code"], "permission_denied")
                self.assertIn("allowed_library_ids", result["content"][0]["text"])

    def test_disabled_server_has_empty_tools_and_refuses_calls(self):
        config = _config(Path("/tmp"), mcp=McpConfig(enabled=False))
        server = McpServer(config, api_client=FakeApiClient())
        self.assertEqual(server.tool_definitions(), [])
        result = server.call_tool("list_libraries", {})
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["error"]["code"], "mcp_disabled")
        listed = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(listed["result"]["tools"], [])

    def test_backend_down_returns_graceful_error(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        config = _config(Path("/tmp"), mcp=McpConfig(
            enabled=True, allowed_library_ids=(self.library_id,),
            api_base_url=f"http://127.0.0.1:{port}",
        ))
        server = McpServer(config)
        result = server.call_tool("list_libraries", {})
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        self.assertIn("PlugScribe local service is not running on", text)
        self.assertIn(f"127.0.0.1:{port}", text)

    def test_get_recording_and_transcript_are_read_only_and_range_aware(self):
        detail = {
            "library_id": self.library_id,
            "recording_key": "a" * 64,
            "ref": f"ps:{self.library_id}:{'a' * 64}",
            "permalink": f"http://plugscribe.internal/v/{self.library_id}/r/{'a' * 64}",
            "topic_title": "长录音",
            "recorded_at": "2026-12-22T09:30:00+08:00",
            "duration_seconds": 100.0,
            "transcript_revision": "rev-1",
            "summary": "这是摘要。",
            "imported_path": "/SHOULD_NOT_LEAK/audio.wav",
            "sources": [{"source_path": "/SHOULD_NOT_LEAK/audio.wav", "device_name": "录音笔"}],
            "preview": {
                "transcript_segments": [
                    {"start": 1.0, "end": 3.0, "text": "第一句。", "speaker": "S1"},
                    {"start": 12.0, "end": 20.0, "text": "库存管理是重点。", "speaker": "S2"},
                    {"start": 30.0, "end": 40.0, "text": "最后一句。", "speaker": "S1"},
                ],
                "speaker_names": {"S1": "张三"},
            },
        }
        server = McpServer(self.config, local_library_id=self.library_id, api_client=FakeApiClient(detail=detail))
        ref = detail["ref"]
        recording = server.call_tool("get_recording", {"ref": ref})
        self.assertFalse(recording["isError"])
        sc = recording["structuredContent"]
        self.assertEqual(sc["transcript_revision"], "rev-1")
        self.assertEqual(sc["summary"], "这是摘要。")
        self.assertNotIn("preview", sc)
        self.assertNotIn("SHOULD_NOT_LEAK", json.dumps(recording, ensure_ascii=False))

        transcript = server.call_tool("get_transcript", {
            "ref": ref, "start_ms": 12000, "end_ms": 20000, "format": "markdown",
        })
        self.assertFalse(transcript["isError"])
        sc = transcript["structuredContent"]
        self.assertFalse(sc["truncated"])
        self.assertIn("库存管理是重点。", sc["transcript"])
        self.assertNotIn("第一句", sc["transcript"])
        self.assertNotIn("最后一句", sc["transcript"])
        self.assertIn("**说话人 2**", sc["transcript"])
        self.assertIn("[00:00:12.000]", sc["transcript"])

    def test_transcript_over_max_chars_truncates_with_continuation_hint(self):
        many = [{"start": i, "end": i + 0.5, "text": f"第{i}句话。"} for i in range(50)]
        detail = {
            "library_id": self.library_id, "recording_key": "a" * 64,
            "ref": f"ps:{self.library_id}:{'a' * 64}",
            "permalink": f"http://plugscribe.internal/v/{self.library_id}/r/{'a' * 64}",
            "topic_title": "很长的录音", "transcript_revision": "rev-long",
            "preview": {"transcript_segments": many, "speaker_names": {}},
        }
        config = replace(self.config, mcp=McpConfig(
            enabled=True, allowed_library_ids=(self.library_id,), max_transcript_chars=100
        ))
        server = McpServer(config, local_library_id=self.library_id, api_client=FakeApiClient(detail=detail))
        result = server.call_tool("get_transcript", {"ref": detail["ref"]})
        self.assertFalse(result["isError"])
        sc = result["structuredContent"]
        self.assertTrue(sc["truncated"])
        self.assertLessEqual(len(sc["transcript"]), 100)
        self.assertIn("start_ms", sc["notice"])
        self.assertIn("start_ms", result["content"][0]["text"])
        self.assertIsInstance(sc["next_start_ms"], int)


class RecordingSearchApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "source").mkdir()
        config = Config(
            source_dir=self.root / "source",
            output_dir=self.root / "output",
            app_data_dir=self.root / "app-data",
            model_path=self.root / "model.bin",
        )
        self.service = AppService(
            self.root / "config.json",
            initial_config=config,
            pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
            credential_store=MemoryCredentialStore(),
            notifier=lambda *_args: None,
        )
        self.db = self.service.database
        self.library_id = self.db.get_state("library_id")
        self.one = _add_recording(
            self.db, self.root, suffix="one", title="供应链复盘",
            recorded_at="2026-12-22T09:30:00+08:00",
            segments=[
                {"start": 1.0, "end": 3.0, "text": "开场与主题无关的闲谈内容。"},
                {"start": 12.3, "end": 15.0, "text": "库存管理是这次会议的重点。"},
                {"start": 20.0, "end": 25.0, "text": "库存的两个关键动作是盘点与补货。"},
            ],
            text="开场与主题无关的闲谈内容。库存管理是这次会议的重点。库存的两个关键动作是盘点与补货。",
        )
        self.two = _add_recording(
            self.db, self.root, suffix="two", title="产品例会",
            recorded_at="2026-12-20T11:00:00+08:00",
            segments=[{"start": 1.0, "end": 2.0, "text": "今天讨论产品需求。"}],
            text="今天讨论产品需求。",
        )
        self.three = _add_recording(
            self.db, self.root, suffix="three", title="库存周报",
            recorded_at="2026-12-18T08:00:00+08:00",
            segments=[{"start": 3.0, "end": 4.0, "text": "库存周报的整体情况。"}],
            text="库存周报的整体情况。",
        )
        try:
            self.server = create_server(self.service, host="127.0.0.1", port=0)
        except PermissionError as error:
            self.service.stop()
            self.temp.cleanup()
            self.skipTest(f"当前测试沙箱不允许绑定本地端口：{error}")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.service.set_dashboard_url(f"http://127.0.0.1:{self.server.server_port}/")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.service.stop()
        self.temp.cleanup()

    def request(self, path: str):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            body = response.read()
            return response.status, json.loads(body) if body else None
        finally:
            connection.close()

    def test_search_returns_timestamped_segment_permalink_and_no_full_text(self):
        status, payload = self.request(
            f"/api/v1/libraries/{self.library_id}/recordings?q={quote('库存')}&limit=10"
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 2)
        item = next(x for x in payload["items"] if x["title"] == "供应链复盘")
        self.assertEqual(item["ref"], f"ps:{self.library_id}:{self.one['content_hash']}")
        self.assertEqual(item["matched_segments"][0]["start_ms"], 12300)
        self.assertEqual(item["matched_segments"][0]["end_ms"], 15000)
        self.assertEqual(
            item["matched_segments"][0]["permalink"],
            f"http://plugscribe.internal/v/{self.library_id}/r/{self.one['content_hash']}?t=12.3&end=15",
        )
        self.assertIn("库存管理是这次会议的重点", item["matched_segments"][0]["quote"])
        dumped = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("/SHOULD_NOT_LEAK/", dumped)
        self.assertNotIn("imported_path", dumped)
        self.assertNotIn("transcript_preview", dumped)
        self.assertLess(len(item["snippet"]), len(self.one["text"]))

    def test_date_filter_and_limit(self):
        status, payload = self.request(
            f"/api/v1/libraries/{self.library_id}/recordings?date_from=2026-12-21&date_to=2026-12-23"
        )
        self.assertEqual(status, 200)
        self.assertEqual([x["title"] for x in payload["items"]], ["供应链复盘"])
        status, payload = self.request(
            f"/api/v1/libraries/{self.library_id}/recordings?limit=1"
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 3)
        self.assertEqual(len(payload["items"]), 1)
        status, payload = self.request(
            f"/api/v1/libraries/{self.library_id}/recordings?date_from=not-a-date"
        )
        self.assertEqual(status, 400)
        self.assertIn("date_from", payload["error"])

    def test_search_enforces_library_scope_and_library_list_shape(self):
        status, payload = self.request(
            f"/api/v1/libraries/v_0000000000/recordings?q={quote('库存')}"
        )
        self.assertEqual(status, 421)
        self.assertEqual(payload["error"], "library_not_on_this_node")
        self.assertNotIn("供应链复盘", json.dumps(payload, ensure_ascii=False))
        status, payload = self.request("/api/v1/libraries")
        self.assertEqual(status, 200)
        self.assertEqual(payload["items"][0]["library_id"], self.library_id)
        self.assertIn("display_name", payload["items"][0])
        self.assertEqual(payload["items"][0]["recording_count"], 3)

    def test_recording_detail_dto_exposes_transcript_revision(self):
        recording = RecordingService(self.db).get(self.one["id"])
        self.assertEqual(recording["transcript_revision"], "rev-one")

    def test_public_settings_expose_event_hook_and_mcp_and_client_config(self):
        settings = self.service.public_settings()
        self.assertIn("event_hook", settings)
        self.assertFalse(settings["event_hook"]["enabled"])
        self.assertEqual(settings["event_hook"]["events"], ["transcription.completed"])
        self.assertIn("mcp", settings)
        self.assertFalse(settings["mcp"]["enabled"])
        self.assertEqual(settings["mcp"]["allowed_library_ids"], [])
        snapshot = self.service.snapshot()
        client = snapshot["mcp_client"]["mcpServers"]["plugscribe"]
        self.assertEqual(client["args"][:2], ["-m", "plugscribe.mcp_server"])
        self.assertEqual(client["args"][-2:], ["--config", str(self.service.config_path)])
        self.assertIn("PYTHONPATH", client["env"])
        self.assertNotIn("secret", json.dumps(snapshot["mcp_client"]).lower())
        runtime = self.service.runtime()
        self.assertEqual(runtime["library_id"], self.library_id)
        self.assertEqual(runtime["mcp_client"], snapshot["mcp_client"])

    def test_mcp_discovers_runtime_port_when_configured_base_url_is_stale(self):
        record = runtime_endpoint.read(self.service.config.app_data_dir)
        self.assertEqual(record["api_base_url"], f"http://127.0.0.1:{self.server.server_port}")
        self.assertEqual(record["library_id"], self.library_id)
        config = replace(self.service.config, mcp=McpConfig(
            enabled=True,
            allowed_library_ids=(self.library_id,),
            api_base_url="http://127.0.0.1:1",
        ))
        server = McpServer(config, local_library_id=self.library_id)
        result = server.call_tool("list_libraries", {})
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"]["libraries"][0]["recording_count"], 3)

    def test_mcp_ignores_runtime_endpoint_for_another_library(self):
        config = replace(self.service.config, mcp=McpConfig(enabled=True, allowed_library_ids=(self.library_id,)))
        other = runtime_endpoint.read(self.service.config.app_data_dir)
        record = dict(other or {})
        record["library_id"] = "v_0000000000"
        runtime_endpoint.publish(self.service.config.app_data_dir, api_base_url=record["api_base_url"], library_id=record["library_id"])
        # The fallback default is intentionally wrong (no listener in this test).
        config = replace(config, mcp=McpConfig(
            enabled=True, allowed_library_ids=(self.library_id,), api_base_url="http://127.0.0.1:1"
        ))
        server = McpServer(config, local_library_id=self.library_id)
        self.assertEqual(server.api.base_url, "http://127.0.0.1:1")

    def test_runtime_endpoint_is_removed_when_service_stops(self):
        path = runtime_endpoint.endpoint_path(self.service.config.app_data_dir)
        self.assertTrue(path.is_file())
        self.service.stop()
        self.assertFalse(path.exists())

    def test_frozen_windows_build_points_client_at_bundled_mcp_executable(self):
        backend = self.root / "backend" / "PlugScribeBackend.exe"
        with patch("plugscribe.app.sys.frozen", True, create=True), patch(
            "plugscribe.app.sys.executable", str(backend),
        ):
            client = self.service.mcp_client_config()["mcpServers"]["plugscribe"]
        self.assertEqual(client["command"], str(backend.parent / "mcp" / "PlugScribeMCP.exe"))
        self.assertEqual(client["args"], ["--config", str(self.service.config_path)])


if __name__ == "__main__":
    unittest.main()
