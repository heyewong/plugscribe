from __future__ import annotations

import json
import io
import os
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from plugscribe.config import Config
from plugscribe.credentials import MemoryCredentialStore
from plugscribe.transcription import MiniMaxTranscriber, TranscriptionError, build_transcriber


class _Response:
    def __init__(self, payload: dict[str, object]):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class SttHubIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.source = root / "source"
        self.output = root / "output"
        self.app_data = root / "app-data"
        self.source.mkdir()
        self.key_file = self.app_data / "client-token"
        self.key_file.parent.mkdir(parents=True)
        self.key_file.write_text("test-token", encoding="utf-8")
        self.chunk = self.app_data / "chunk.mp3"
        self.chunk.write_bytes(b"fake audio")

    def tearDown(self):
        self.temp_dir.cleanup()

    def config_values(self, **overrides):
        values = {
            "source_dir": str(self.source),
            "output_dir": str(self.output),
            "app_data_dir": str(self.app_data),
            "model_path": str(self.app_data / "model.bin"),
            "transcription_provider": "minimax",
        }
        values.update(overrides)
        return values

    def test_default_minimax_profile_remains_https_only(self):
        with self.assertRaisesRegex(ValueError, "必须使用 HTTPS"):
            Config.from_dict(self.config_values(minimax_endpoint="http://10.0.0.10:8188/v1/speech_to_text"))

    def test_stt_hub_profile_allows_tailscale_http_and_round_trips(self):
        values = self.config_values(
            minimax_endpoint="http://10.0.0.10:8188/v1/speech_to_text",
            minimax_endpoint_profile="stt-hub",
        )
        config = Config.from_dict(values)
        self.assertEqual(config.minimax_endpoint_profile, "stt-hub")
        self.assertEqual(config.to_dict()["minimax_endpoint_profile"], "stt-hub")
        self.assertEqual(config.stt_hub_chunk_seconds, 120)
        self.assertEqual(config.stt_hub_overlap_seconds, 2)
        self.assertEqual(config.minimax_chunk_seconds, 240)
        self.assertEqual(config.minimax_overlap_seconds, 8)

    def test_build_transcriber_passes_explicit_stt_hub_profile(self):
        config = Config.from_dict(self.config_values(
            stt_hub_api_key_file=str(self.key_file),
            minimax_endpoint="http://10.0.0.10:8188/v1/speech_to_text",
            minimax_endpoint_profile="stt-hub",
            stt_hub_chunk_seconds=120,
            stt_hub_overlap_seconds=2,
        ))
        transcriber = build_transcriber(config)
        self.assertIsInstance(transcriber, MiniMaxTranscriber)
        self.assertEqual(transcriber.endpoint_profile, "stt-hub")
        self.assertEqual(transcriber.request_model, "whisperx-large-v3")
        self.assertEqual(transcriber.chunk_seconds, 120)
        self.assertEqual(transcriber.overlap_seconds, 2)

    def test_provider_specific_chunking_settings_are_independent(self):
        config = Config.from_dict(self.config_values(
            stt_hub_api_key_file=str(self.key_file),
            minimax_endpoint="http://10.0.0.10:8188/v1/speech_to_text",
            minimax_endpoint_profile="stt-hub",
            minimax_chunk_seconds=240,
            minimax_overlap_seconds=8,
            stt_hub_chunk_seconds=120,
            stt_hub_overlap_seconds=2,
        ))
        transcriber = build_transcriber(config)
        self.assertEqual(transcriber.chunk_seconds, config.stt_hub_chunk_seconds)
        self.assertEqual(transcriber.overlap_seconds, config.stt_hub_overlap_seconds)
        self.assertEqual(config.to_dict()["minimax_chunk_seconds"], 240)
        self.assertEqual(config.to_dict()["stt_hub_chunk_seconds"], 120)

    def test_remote_credentials_are_isolated_by_profile(self):
        minimax_key = self.app_data / "minimax.key"
        minimax_key.write_text("minimax-token", encoding="utf-8")
        official = Config.from_dict(self.config_values(
            minimax_api_key_file=str(minimax_key),
            stt_hub_api_key_file=str(self.key_file),
        ))
        hub = Config.from_dict(self.config_values(
            minimax_api_key_file=str(minimax_key),
            stt_hub_api_key_file=str(self.key_file),
            minimax_endpoint="http://10.0.0.10:8188/v1/speech_to_text",
            minimax_endpoint_profile="stt-hub",
        ))
        self.assertEqual(build_transcriber(official).api_key_file, minimax_key.resolve())
        self.assertEqual(build_transcriber(hub).api_key_file, self.key_file.resolve())
        if os.name != "nt":
            self.assertEqual(official.to_dict()["minimax_api_key_file"], str(minimax_key.resolve()))
            self.assertEqual(official.to_dict()["stt_hub_api_key_file"], str(self.key_file.resolve()))

    def test_official_minimax_reads_keychain_and_never_requires_file(self):
        config = Config.from_dict(self.config_values())
        transcriber = build_transcriber(config, credential_store=MemoryCredentialStore({"minimax": "keychain-value"}))
        self.assertEqual(transcriber._api_key(), "keychain-value")
        missing = build_transcriber(config, credential_store=MemoryCredentialStore())
        with self.assertRaisesRegex(TranscriptionError, "尚未配置 MiniMax"):
            missing._api_key()

    def test_legacy_remote_settings_migrate_only_to_active_profile(self):
        config = Config.from_dict(self.config_values(
            minimax_endpoint="http://10.0.0.10:8188/v1/speech_to_text",
            minimax_endpoint_profile="stt-hub",
            minimax_chunk_seconds=111,
            minimax_overlap_seconds=3,
        ))
        self.assertEqual(config.stt_hub_chunk_seconds, 111)
        self.assertEqual(config.stt_hub_overlap_seconds, 3)
        self.assertEqual(config.minimax_chunk_seconds, 240)
        self.assertEqual(config.minimax_overlap_seconds, 8)

    @unittest.skipIf(os.name == "nt", "Windows intentionally rejects the local provider")
    def test_legacy_local_config_gets_new_remote_defaults(self):
        values = self.config_values(
            transcription_provider="local",
            minimax_chunk_seconds=120,
            minimax_overlap_seconds=2,
        )
        config = Config.from_dict(values)
        self.assertEqual(config.minimax_chunk_seconds, 240)
        self.assertEqual(config.minimax_overlap_seconds, 8)
        self.assertEqual(config.stt_hub_chunk_seconds, 120)
        self.assertEqual(config.stt_hub_overlap_seconds, 2)

    def test_stt_hub_profile_rejects_public_http_endpoint(self):
        with self.assertRaisesRegex(ValueError, "私网或 Tailscale"):
            Config.from_dict(self.config_values(
                minimax_endpoint="http://8.8.8.8:8188/v1/speech_to_text",
                minimax_endpoint_profile="stt-hub",
            ))

    def test_stt_hub_reads_store_before_legacy_file(self):
        key_file = self.temp_dir.name and Path(self.temp_dir.name) / "token"
        key_file.write_text("legacy", encoding="utf-8")
        config = Config(**{**self.config_values(minimax_endpoint_profile="stt-hub", minimax_endpoint="http://10.0.0.10:8188/v1/speech_to_text"), "stt_hub_api_key_file": key_file})
        transcriber = build_transcriber(config, MemoryCredentialStore({"stt-hub": "stored"}))
        self.assertEqual(transcriber._api_key(), "stored")
        fallback = build_transcriber(config, MemoryCredentialStore())
        self.assertEqual(fallback._api_key(), "legacy")

    def test_stt_hub_maps_compatibility_model_only_on_wire(self):
        transcriber = MiniMaxTranscriber(
            self.key_file,
            "ffmpeg",
            model="asr-1.0",
            endpoint="http://10.0.0.10:8188/v1/speech_to_text",
            endpoint_profile="stt-hub",
        )
        captured = {}

        def fake_urlopen(request, timeout):
            captured["body"] = request.data
            captured["timeout"] = timeout
            return _Response({
                "text": "测试完成",
                "segments": [{"start": 0, "end": 1, "text": "测试完成"}],
            })

        with patch("plugscribe.transcription.urlopen", side_effect=fake_urlopen):
            result = transcriber._request_chunk(self.chunk, "test-token")

        self.assertIn(b'name="model"\r\n\r\nwhisperx-large-v3', captured["body"])
        self.assertEqual(result["text"], "测试完成")
        self.assertEqual(transcriber.request_model, "whisperx-large-v3")

    def test_stt_hub_result_records_effective_and_requested_models(self):
        transcriber = MiniMaxTranscriber(
            self.key_file,
            "ffmpeg",
            model="asr-1.0",
            endpoint="http://10.0.0.10:8188/v1/speech_to_text",
            endpoint_profile="stt-hub",
        )
        with patch.object(transcriber, "_split_audio", return_value=[(self.chunk, 0)]), \
                patch("plugscribe.transcription.urlopen", return_value=_Response({
                    "text": "测试完成",
                    "segments": [{"start": 0, "end": 1, "text": "测试完成"}],
                })):
            result = transcriber.transcribe(
                self.chunk,
                task_id="task",
                content_hash="hash",
                source_filename="sample.mp3",
            )

        self.assertEqual(result["processing"]["provider"], "stt-hub")
        self.assertEqual(result["processing"]["engine"], "stt-hub")
        self.assertEqual(result["processing"]["model"], "whisperx-large-v3")
        self.assertEqual(result["processing"]["requested_model"], "asr-1.0")

    def test_minimax_profile_does_not_remap_asr_model(self):
        transcriber = MiniMaxTranscriber(self.key_file, "ffmpeg", model="asr-1.0")
        captured = {}

        def fake_urlopen(request, timeout):
            captured["body"] = request.data
            return _Response({"text": "MiniMax", "segments": []})

        with patch("plugscribe.transcription.urlopen", side_effect=fake_urlopen):
            transcriber._request_chunk(self.chunk, "test-token")

        self.assertIn(b'name="model"\r\n\r\nasr-1.0', captured["body"])
        self.assertEqual(transcriber.request_model, "asr-1.0")

    def test_stt_hub_error_preserves_canonical_error_category(self):
        transcriber = MiniMaxTranscriber(
            self.key_file,
            "ffmpeg",
            endpoint="http://10.0.0.10:8188/v1/speech_to_text",
            endpoint_profile="stt-hub",
        )
        response = _Response({"base_resp": {"status_code": 400, "status_msg": "unsupported_option"}})
        with patch("plugscribe.transcription.urlopen", return_value=response):
            with self.assertRaisesRegex(TranscriptionError, r"stt-hub 语音识别失败：unsupported_option"):
                transcriber._request_chunk(self.chunk, "test-token")

    def test_stt_hub_sync_timeout_polls_job_until_result(self):
        transcriber = MiniMaxTranscriber(
            self.key_file,
            "ffmpeg",
            endpoint="http://10.0.0.10:8188/v1/speech_to_text",
            endpoint_profile="stt-hub",
        )
        headers = Message()
        headers["X-STT-Job-ID"] = "tr_timeout"
        timeout_error = HTTPError(
            "http://10.0.0.10:8188/v1/speech_to_text",
            504,
            "Gateway Timeout",
            headers,
            io.BytesIO(json.dumps({"error": {"code": "upstream_timeout"}}).encode()),
        )
        calls: list[str] = []

        def fake_urlopen(request, timeout):
            calls.append(request.full_url)
            if len(calls) == 1:
                raise timeout_error
            if len(calls) == 2:
                return _Response({"status": "processing"})
            if len(calls) == 3:
                return _Response({"status": "completed"})
            return _Response({
                "text": "轮询结果",
                "segments": [{"start": 0, "end": 1, "text": "轮询结果"}],
            })

        with patch("plugscribe.transcription.urlopen", side_effect=fake_urlopen), \
                patch("plugscribe.transcription.time.sleep"):
            result = transcriber._request_chunk(self.chunk, "test-token")

        self.assertEqual(result["text"], "轮询结果")
        self.assertEqual(calls[1], "http://10.0.0.10:8188/v1/transcriptions/tr_timeout")
        self.assertEqual(calls[-1], "http://10.0.0.10:8188/v1/transcriptions/tr_timeout/result")

    def test_stt_hub_timeout_retries_same_idempotency_key(self):
        transcriber = MiniMaxTranscriber(
            self.key_file,
            "ffmpeg",
            endpoint="http://10.0.0.10:8188/v1/speech_to_text",
            endpoint_profile="stt-hub",
        )
        timeout_error = HTTPError(
            "http://10.0.0.10:8188/v1/speech_to_text",
            504,
            "Gateway Timeout",
            {},
            io.BytesIO(json.dumps({"error": {"code": "upstream_timeout"}}).encode()),
        )
        calls = []

        def fake_urlopen(request, timeout):
            calls.append(request)
            if len(calls) == 1:
                raise timeout_error
            return _Response({
                "text": "恢复结果",
                "segments": [{"start": 0, "end": 1, "text": "恢复结果"}],
            })

        with patch("plugscribe.transcription.urlopen", side_effect=fake_urlopen), \
                patch("plugscribe.transcription.time.sleep"):
            result = transcriber._request_chunk(self.chunk, "test-token")

        self.assertEqual(result["text"], "恢复结果")
        keys = [request.get_header("Idempotency-key") for request in calls]
        self.assertEqual(len(keys), 2)
        self.assertTrue(keys[0])
        self.assertEqual(keys[0], keys[1])

    def test_stt_hub_nested_error_code_is_not_rendered_as_raw_dict(self):
        transcriber = MiniMaxTranscriber(
            self.key_file,
            "ffmpeg",
            endpoint="http://10.0.0.10:8188/v1/speech_to_text",
            endpoint_profile="stt-hub",
        )
        response = _Response({"error": {"code": "unsupported_option", "message": "model rejected"}})
        with patch("plugscribe.transcription.urlopen", return_value=response):
            with self.assertRaisesRegex(TranscriptionError, r"stt-hub 语音识别失败：unsupported_option"):
                transcriber._request_chunk(self.chunk, "test-token")


if __name__ == "__main__":
    unittest.main()
