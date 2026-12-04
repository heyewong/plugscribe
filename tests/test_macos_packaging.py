from __future__ import annotations

import importlib.util
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).parents[1] / "packaging/macos/import_config.py"
SPEC = importlib.util.spec_from_file_location("plugscribe_macos_import_config", MODULE_PATH)
assert SPEC and SPEC.loader
IMPORT_CONFIG = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(IMPORT_CONFIG)

BUILD_SPEC = importlib.util.spec_from_file_location("plugscribe_macos_builder", Path(__file__).parents[1] / "packaging/macos/build_app.py")
assert BUILD_SPEC and BUILD_SPEC.loader
BUILD_APP = importlib.util.module_from_spec(BUILD_SPEC)
BUILD_SPEC.loader.exec_module(BUILD_APP)


class MacOSConfigImportTests(unittest.TestCase):
    def test_beta_release_maps_to_numeric_macos_plist_versions(self):
        self.assertEqual(BUILD_APP.macos_bundle_versions("0.1.0-beta.1"), ("0.1.0", "0.1.0.1"))

    def test_other_semver_prereleases_and_build_metadata_are_supported(self):
        self.assertEqual(BUILD_APP.macos_bundle_versions("1.2.3-rc.4"), ("1.2.3", "1.2.3.4"))
        self.assertEqual(BUILD_APP.macos_bundle_versions("1.2.3+sha.abc"), ("1.2.3", "1.2.3"))
        self.assertEqual(BUILD_APP.macos_bundle_versions("1.2.3-alpha"), ("1.2.3", "1.2.3.0"))

    def test_invalid_release_version_is_rejected(self):
        with self.assertRaises(SystemExit):
            BUILD_APP.macos_bundle_versions("1.2")

    def test_import_strips_credential_values_and_does_not_move_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source-config.json"
            target = root / "Library/Application Support/PlugScribe/config.json"
            source.write_text(json.dumps({
                "source_dir": "/Volumes/REC",
                "output_dir": "/tmp/results",
                "minimax_api_key_file": "/Users/dev/.keys/minimax",
                "nested": {"deepseek_api_key": "secret"},
                "app_data_dir": str(root / "existing-assets"),
            }), encoding="utf-8")

            IMPORT_CONFIG.write_imported_config(source, target)
            imported = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(imported["source_dir"], "/Volumes/REC")
            self.assertEqual(imported["app_data_dir"], str(root / "existing-assets"))
            self.assertEqual(imported["minimax_api_key_file"], "")
            self.assertEqual(imported["nested"]["deepseek_api_key"], "")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertFalse((root / "existing-assets").exists())

    def test_existing_target_is_never_overwritten_without_force(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.json"
            target = root / "target.json"
            source.write_text('{"source_dir": "/Volumes/REC"}', encoding="utf-8")
            target.write_text('{"keep": true}', encoding="utf-8")
            with self.assertRaises(FileExistsError):
                IMPORT_CONFIG.prepare_import(source, target)
            self.assertEqual(target.read_text(encoding="utf-8"), '{"keep": true}')


if __name__ == "__main__":
    unittest.main()
