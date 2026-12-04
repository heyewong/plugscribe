from __future__ import annotations

import os
import plistlib
import shutil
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


@unittest.skipIf(os.name == "nt", "POSIX swap helper is used only by the macOS updater")
class SwapScriptTests(unittest.TestCase):
    def run_swap(self, *, check: str, wait: str = "0") -> tuple[int, Path, Path, Path]:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        target = make_app(root, "Installed.app")
        staged = make_app(root, "Staged.app")
        marker = root / "pending-swap.json"
        marker.write_text("{}", encoding="utf-8")
        script = update_replace.swap_script(target, staged, pid=999_999, marker=marker, suffix="test")
        helper = root / "helper.sh"
        helper.write_text(script, encoding="utf-8")
        env = {**os.environ, "PLUGSCRIBE_SWAP_LAUNCH": "true", "PLUGSCRIBE_SWAP_CHECK": check, "PLUGSCRIBE_SWAP_WAIT": wait}
        result = subprocess.run(["/bin/sh", str(helper)], env=env, capture_output=True, text=True)
        return result.returncode, target, root, marker

    def test_successful_swap_replaces_and_cleans_up(self):
        code, target, root, marker = self.run_swap(check="true", wait="1")
        self.assertEqual(code, 0)
        self.assertEqual((target / "Contents" / "Resources" / "marker.txt").read_text(), "Staged.app")
        self.assertFalse((Path(str(target) + ".old-test")).exists())
        self.assertFalse((root / "Staged.app").exists())
        self.assertFalse(marker.exists())

    def test_failed_relaunch_rolls_back(self):
        code, target, root, marker = self.run_swap(check="false")
        self.assertEqual(code, 1)
        self.assertEqual((target / "Contents" / "Resources" / "marker.txt").read_text(), "Installed.app")
        self.assertFalse((Path(str(target) + ".old-test")).exists())
        self.assertTrue((Path(str(target) + ".failed-test")).exists())
        self.assertFalse(marker.exists())

    def test_missing_staged_app_restores_target(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        target = make_app(root, "Installed.app")
        staged = make_app(root, "Staged.app")
        shutil.rmtree(staged)
        marker = root / "pending-swap.json"
        marker.write_text("{}", encoding="utf-8")
        script = update_replace.swap_script(target, staged, pid=999_999, marker=marker, suffix="test")
        helper = root / "helper.sh"
        helper.write_text(script, encoding="utf-8")
        env = {**os.environ, "PLUGSCRIBE_SWAP_LAUNCH": "true", "PLUGSCRIBE_SWAP_CHECK": "true", "PLUGSCRIBE_SWAP_WAIT": "0"}
        code = subprocess.run(["/bin/sh", str(helper)], env=env, capture_output=True, text=True).returncode
        self.assertEqual(code, 1)
        self.assertEqual((target / "Contents" / "Resources" / "marker.txt").read_text(), "Installed.app")
        self.assertFalse(marker.exists())

    def test_spawn_writes_an_executable_helper(self):
        with tempfile.TemporaryDirectory() as directory:
            path = update_replace.spawn_swap("#!/bin/sh\nexit 0\n", Path(directory))
            self.assertTrue(path.is_file())
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)


class MarkerTests(unittest.TestCase):
    def test_write_read_clear_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(update_replace.read_pending_marker(root))
            marker = update_replace.write_pending_marker(root, version="0.1.0-beta.7", staged="/tmp/Staged.app", pid=123)
            self.assertTrue(marker.is_file())
            value = update_replace.read_pending_marker(root)
            self.assertEqual((value["version"], value["pid"]), ("0.1.0-beta.7", 123))
            update_replace.clear_pending_marker(root)
            self.assertIsNone(update_replace.read_pending_marker(root))

    def test_running_app_bundle_is_detected_outside_a_bundle(self):
        # The test process runs from the repository, not from a .app.
        self.assertIsNone(update_replace.running_app_bundle())


class PrepareTests(unittest.TestCase):
    def test_prepare_writes_marker_and_spawns_helper(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = make_app(root, "Installed.app")
            staged_source = make_app(root, "source")

            def stager(dmg, staging_root):
                staging_root.mkdir(parents=True, exist_ok=True)
                staged = staging_root / "Installed.app"
                shutil.copytree(staged_source, staged)
                return staged

            spawned: list[str] = []

            def spawner(script, spawn_dir):
                spawned.append(script)
                path = spawn_dir / "helper.sh"
                path.write_text(script, encoding="utf-8")
                return path

            result = update_replace.prepare_in_place_update(
                root / "PlugScribe.dmg", target_app=target, app_data_dir=root / "app",
                launcher_pid=4242, version="0.1.0-beta.7", stager=stager, spawner=spawner,
            )
            self.assertTrue(Path(result["marker"]).is_file())
            self.assertEqual(update_replace.read_pending_marker(root / "app")["pid"], 4242)
            self.assertEqual(len(spawned), 1)
            self.assertIn("PID=4242", spawned[0])
            self.assertIn(str(target), spawned[0])
            self.assertIn(result["marker"], spawned[0])


if __name__ == "__main__":
    unittest.main()
