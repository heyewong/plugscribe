import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from plugscribe import platform_support
from plugscribe.config import Config


class WindowsFoundationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.values = {
            "source_dir": str(self.root / "source"),
            "output_dir": str(self.root / "output"),
            "model_path": str(self.root / "model.bin"),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_windows_default_folders_and_fresh_provider(self):
        with patch.object(platform_support, "is_windows", return_value=True), \
             patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Users\Ada\AppData\Local", "USERPROFILE": r"C:\Users\Ada"}, clear=False):
            self.assertEqual(platform_support.default_app_data_dir(), Path(r"C:\Users\Ada\AppData\Local/PlugScribe"))
            self.assertEqual(platform_support.default_library_dir(), Path(r"C:\Users\Ada/Documents/PlugScribe"))
            config = Config.from_dict(self.values)
        self.assertEqual(config.transcription_provider, "minimax")

    def test_windows_rejects_local_provider(self):
        with patch.object(platform_support, "is_windows", return_value=True):
            with self.assertRaises(ValueError):
                Config.from_dict({**self.values, "transcription_provider": "local"})

    def test_stt_hub_normalizes_provider_and_profile(self):
        values = {**self.values, "transcription_provider": "stt-hub",
                  "minimax_endpoint": "http://localhost:8188/v1/speech_to_text"}
        with patch.object(platform_support, "is_windows", return_value=True):
            config = Config.from_dict(values)
        self.assertEqual(config.transcription_provider, "minimax")
        self.assertEqual(config.minimax_endpoint_profile, "stt-hub")

    def test_windows_serialization_omits_key_file_paths(self):
        values = {**self.values, "minimax_api_key_file": "secret", "stt_hub_api_key_file": "token"}
        with patch.object(platform_support, "is_windows", return_value=True):
            persisted = Config.from_dict(values).to_dict()
        self.assertNotIn("minimax_api_key_file", persisted)
        self.assertNotIn("stt_hub_api_key_file", persisted)

    def test_platform_info(self):
        with patch.object(platform_support, "is_windows", return_value=True):
            info = platform_support.platform_info()
        self.assertTrue(info["windows"])
        self.assertEqual(info["default_provider"], "minimax")
        self.assertFalse(info["supports_local_transcription"])


if __name__ == "__main__":
    unittest.main()
