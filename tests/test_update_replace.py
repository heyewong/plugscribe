from __future__ import annotations

import os
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from plugscribe import update_replace


def make_app(root: Path, name: str = "PlugScribe.app", *, executable: str = "PlugScribe", with_binary: bool = True) -> Path:
    app = root / name
    (app / "Contents" / "MacOS").mkdir(parents=True, exist_ok=True)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": executable}))
    (app / "Contents" / "Resources").mkdir(exist_ok=True)
    (app / "Contents" / "Resources" / "marker.txt").write_text(name, encoding="utf-8")
    if with_binary:
        (app / "Contents" / "MacOS" / executable).write_text("binary", encoding="utf-8")
    return app


class GuardTests(unittest.TestCase):
    def test_unsupported_platform(self):
        with patch.object(update_replace.sys, "platform", "linux"):
            self.assertFalse(update_replace.supported(Path("/Applications/PlugScribe.app")))

    def test_supported_requires_a_bundle(self):
        with patch.object(update_replace.sys, "platform", "darwin"):
            with tempfile.TemporaryDirectory() as directory:
                self.assertFalse(update_replace.supported(Path(directory) / "Missing.app"))

    def test_bundle_executable_is_read_and_validated(self):
        with tempfile.TemporaryDirectory() as directory:
            app = make_app(Path(directory))
            self.assertEqual(update_replace.bundle_executable(app), "PlugScribe")
            (app / "Contents" / "Info.plist").write_bytes(b"not a plist")
            with self.assertRaises(update_replace.ReplaceError):
                update_replace.bundle_executable(app)


class StageTests(unittest.TestCase):
    def test_stage_copies_single_app_and_detaches(self):
        calls: list[list[str]] = []

        def runner(command: list[str]) -> None:
            calls.append(command)
            if command[1] == "attach":
                mount = Path(command[command.index("-mountpoint") + 1])
                make_app(mount)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dmg = root / "PlugScribe.dmg"
            dmg.write_bytes(b"dmg")
            staged = update_replace.stage_app_from_dmg(dmg, root / "staging", runner=runner)
            self.assertEqual(staged.name, "PlugScribe.app")
            self.assertTrue((staged / "Contents" / "Resources" / "marker.txt").is_file())
            self.assertEqual([call[1] for call in calls], ["attach", "detach"])

    def test_stage_rejects_wrong_bundle_count(self):
        def runner(command: list[str]) -> None:
            if command[1] == "attach":
                mount = Path(command[command.index("-mountpoint") + 1])
                make_app(mount, "One.app")
                make_app(mount, "Two.app")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dmg = root / "PlugScribe.dmg"
            dmg.write_bytes(b"dmg")
            with self.assertRaises(update_replace.ReplaceError):
                update_replace.stage_app_from_dmg(dmg, root / "staging", runner=runner)

    def test_stage_rejects_incomplete_bundle(self):
        def runner(command: list[str]) -> None:
            if command[1] == "attach":
                mount = Path(command[command.index("-mountpoint") + 1])
                app = make_app(mount)
                (app / "Contents" / "MacOS").rename(app / "Contents" / "MacOS-moved")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dmg = root / "PlugScribe.dmg"
            dmg.write_bytes(b"dmg")
            with self.assertRaises(update_replace.ReplaceError):
                update_replace.stage_app_from_dmg(dmg, root / "staging", runner=runner)


class SwapScriptTests(unittest.TestCase):
    def run_swap(self, *, check: str, wait: str = "0") -> tuple[int, Path, Path]:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        target = make_app(root, "Installed.app")
        staged = make_app(root, "Staged.app")
        script = update_replace.swap_script(target, staged, pid=999_999, suffix="test")
        helper = root / "helper.sh"
        helper.write_text(script, encoding="utf-8")
        env = {**os.environ, "PLUGSCRIBE_SWAP_LAUNCH": "true", "PLUGSCRIBE_SWAP_CHECK": check, "PLUGSCRIBE_SWAP_WAIT": wait}
        result = subprocess.run(["/bin/sh", str(helper)], env=env, capture_output=True, text=True)
        return result.returncode, target, root

    def test_successful_swap_replaces_and_cleans_up(self):
        code, target, root = self.run_swap(check="true", wait="1")
        self.assertEqual(code, 0)
        self.assertEqual((target / "Contents" / "Resources" / "marker.txt").read_text(), "Staged.app")
        self.assertFalse((Path(str(target) + ".old-test")).exists())
        self.assertFalse((root / "Staged.app").exists())

    def test_failed_relaunch_rolls_back(self):
        code, target, root = self.run_swap(check="false")
        self.assertEqual(code, 1)
        self.assertEqual((target / "Contents" / "Resources" / "marker.txt").read_text(), "Installed.app")
        self.assertFalse((Path(str(target) + ".old-test")).exists())
        self.assertTrue((Path(str(target) + ".failed-test")).exists())

    def test_spawn_writes_an_executable_helper(self):
        with tempfile.TemporaryDirectory() as directory:
            path = update_replace.spawn_swap("#!/bin/sh\nexit 0\n", Path(directory))
            self.assertTrue(path.is_file())
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)


if __name__ == "__main__":
    unittest.main()
