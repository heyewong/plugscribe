from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).parents[1] / "packaging/macos/audit_release.py"
SPEC = importlib.util.spec_from_file_location("plugscribe_macos_audit", MODULE_PATH)
assert SPEC and SPEC.loader
AUDIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)


class MacOSReleaseGateTests(unittest.TestCase):
    def test_voiceprint_profiles_cannot_ship_in_package(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "PlugScribe.app"
            profile = app / "Contents/Resources/voiceprints/profiles.json"
            profile.parent.mkdir(parents=True)
            profile.write_text("{}", encoding="utf-8")
            self.assertEqual(AUDIT.forbidden_bundle_files(app), [str(profile.relative_to(app))])

    def test_forbidden_user_assets_are_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "PlugScribe.app"
            (app / "Contents/Resources/app").mkdir(parents=True)
            (app / "Contents/Resources/app/config.json").write_text("{}", encoding="utf-8")
            (app / "Contents/Resources/app/recording.wav").write_bytes(b"audio")
            matches = AUDIT.forbidden_bundle_files(app)
            self.assertEqual(matches, [
                str(Path("Contents") / "Resources" / "app" / "config.json"),
                str(Path("Contents") / "Resources" / "app" / "recording.wav"),
            ])

    def test_clean_bundle_has_no_forbidden_user_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "PlugScribe.app"
            (app / "Contents/Resources/app").mkdir(parents=True)
            (app / "Contents/Resources/app/main.py").write_text("print('ok')", encoding="utf-8")
            self.assertEqual(AUDIT.forbidden_bundle_files(app), [])

    def test_application_source_files_are_visible_to_release_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "PlugScribe.app"
            source = app / "Contents/Resources/app/plugscribe"
            source.mkdir(parents=True)
            (source / "app.py").write_text("print('source')", encoding="utf-8")
            self.assertEqual(
                AUDIT.application_source_files(app),
                [str(Path("Contents") / "Resources" / "app" / "plugscribe" / "app.py")],
            )


if __name__ == "__main__":
    unittest.main()
