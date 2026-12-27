from __future__ import annotations

import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from plugscribe.update_install import (
    InstallError,
    download_installer,
    launch_installer,
    validate_installer_entry,
)


def entry_for(payload: bytes, *, filename: str = "PlugScribe-unsigned-arm64.dmg", url: str | None = None, size: int | None = None, sha256: str | None = None) -> dict:
    digest = sha256 if sha256 is not None else hashlib.sha256(payload).hexdigest()
    return {
        "filename": filename,
        "url": url if url is not None else f"https://release.0ma.ai/dl/plugscribe/beta/v0.1.0-beta.6/{digest}/{filename}",
        "size": size if size is not None else len(payload),
        "sha256": digest,
        "_payload": payload,
    }


class FakeStream:
    def __init__(self, payload: bytes):
        self._buffer = payload
        self._position = 0

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            block, self._position = self._buffer[self._position:], len(self._buffer)
            return block
        block = self._buffer[self._position:self._position + size]
        self._position += len(block)
        return block

    def __enter__(self) -> "FakeStream":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def opener_for(payload: bytes):
    def _open(request, timeout=None):  # noqa: ARG001
        return FakeStream(payload)
    return _open


class ValidateEntryTests(unittest.TestCase):
    def test_valid_entry_is_normalized(self):
        prepared = validate_installer_entry(entry_for(b"payload"))
        self.assertEqual(set(prepared), {"filename", "url", "size", "sha256"})

    def test_windows_exe_entry_is_accepted(self):
        prepared = validate_installer_entry(entry_for(b"win", filename="PlugScribe-0.1.0-beta.6-windows-x64.exe"))
        self.assertTrue(prepared["filename"].endswith(".exe"))

    def test_content_addressed_artifacts_url_is_accepted(self):
        digest = "a" * 64
        prepared = validate_installer_entry(entry_for(
            b"payload",
            url=(
                "https://release.0ma.ai/artifacts/plugscribe/desktop/darwin-arm64/"
                f"v0.1.0-beta.6/{digest}/PlugScribe-unsigned-arm64.dmg"
            ),
        ))
        self.assertIn("/artifacts/plugscribe/desktop/darwin-arm64/", prepared["url"])

    def test_untrusted_entries_are_rejected(self):
        cases = [
            {"filename": "app.bin", "url": "https://release.0ma.ai/x/app.bin", "size": 1, "sha256": "a" * 64},
            {"filename": "../evil.dmg", "url": "https://release.0ma.ai/x/evil.dmg", "size": 1, "sha256": "a" * 64},
            {"filename": "app.dmg", "url": "http://release.0ma.ai/x/app.dmg", "size": 1, "sha256": "a" * 64},
            {"filename": "app.dmg", "url": "https://evil.example/app.dmg", "size": 1, "sha256": "a" * 64},
            {"filename": "app.dmg", "url": "https://release.0ma.ai/x/app.dmg", "size": 0, "sha256": "a" * 64},
            {"filename": "app.dmg", "url": "https://release.0ma.ai/x/app.dmg", "size": 1, "sha256": "short"},
            "not-a-dict",
        ]
        for case in cases:
            with self.assertRaises(InstallError, msg=str(case)):
                validate_installer_entry(case)


class DownloadTests(unittest.TestCase):
    def test_download_streams_verifies_and_promotes(self):
        payload = b"plugscribe-installer" * 100
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            seen: list[tuple[int, int]] = []
            path = download_installer(
                entry_for(payload),
                root,
                opener=opener_for(payload),
                chunk_size=7,
                on_progress=lambda received, total: seen.append((received, total)),
            )
            self.assertEqual(path.read_bytes(), payload)
            self.assertFalse((root / (path.name + ".part")).exists())
            self.assertEqual(seen[-1], (len(payload), len(payload)))

    def test_size_mismatch_is_rejected_and_leaves_nothing(self):
        payload = b"short"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bad = entry_for(payload, size=len(payload) + 10)
            with self.assertRaises(InstallError):
                download_installer(bad, root, opener=opener_for(payload))
            self.assertEqual(list(root.iterdir()), [])

    def test_digest_mismatch_is_rejected_and_leaves_nothing(self):
        payload = b"payload"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bad = entry_for(payload, sha256="b" * 64)
            with self.assertRaises(InstallError):
                download_installer(bad, root, opener=opener_for(payload))
            self.assertEqual(list(root.iterdir()), [])

    def test_network_error_is_wrapped(self):
        def failing(request, timeout=None):  # noqa: ARG001
            raise OSError("offline")

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(InstallError):
                download_installer(entry_for(b"x"), Path(directory), opener=failing)


class LaunchTests(unittest.TestCase):
    def test_launch_invokes_the_handler(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.dmg"
            path.write_bytes(b"x")
            launched: list[Path] = []
            launch_installer(path, launcher=launched.append)
            self.assertEqual(launched, [path])

    def test_missing_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(InstallError):
                launch_installer(Path(directory) / "absent.dmg", launcher=lambda _: None)


class AppServiceInstallTests(unittest.TestCase):
    def setUp(self):
        from plugscribe.app import AppService
        from plugscribe.config import Config
        from plugscribe.credentials import MemoryCredentialStore
        from plugscribe.pipeline import Pipeline

        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.config = Config(source_dir=root / "source", output_dir=root / "output", app_data_dir=root / "app", model_path=root / "model.bin")
        self.built: list[dict] = []
        self.launched: list[Path] = []
        self.service = AppService(
            root / "config.json",
            initial_config=self.config,
            pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
            credential_store=MemoryCredentialStore(),
            opener=self.launched.append,
            update_downloader=self._download,
        )

    def tearDown(self):
        self.temp.cleanup()

    def _download(self, entry, target_dir, *, on_progress=None):
        self.built.append(entry)
        target_dir = Path(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        path = target_dir / entry["filename"]
        path.write_bytes(b"installer")
        if on_progress is not None:
            on_progress(len(b"installer"), len(b"installer"))
        return path

    def install_available(self):
        import json

        from plugscribe import ed25519
        from plugscribe.update_check import UpdateChecker
        from plugscribe.update_signing import sign_manifest

        seed = bytes(range(32))
        payload = sign_manifest({
            "schema": 1, "product": "plugscribe", "channel": "beta",
            "release": "0.1.0-beta.7", "published_at": "2026-10-13T11:23:01Z",
            "desktop": {"darwin-arm64": {"filename": "PlugScribe-unsigned-arm64.dmg",
                                         "url": "https://release.0ma.ai/dl/plugscribe/beta/v0.1.0-beta.7/" + "c" * 64 + "/PlugScribe-unsigned-arm64.dmg",
                                         "size": 9, "sha256": "c" * 64}},
        }, seed, key_id="test")

        def opener(request, timeout=None):  # noqa: ARG001
            return FakeStream(json.dumps(payload).encode())

        self.service.update_checker = UpdateChecker(
            lambda: "0.1.0-beta.6", opener=opener, platform_key=lambda: "darwin-arm64",
            public_keys={"test": ed25519.public_key(seed)},
        )

    def install_stable_available(self):
        import json

        from plugscribe import ed25519
        from plugscribe.update_check import UpdateChecker
        from plugscribe.update_signing import sign_manifest

        seed = bytes(range(32))
        payload = sign_manifest({
            "schema": 1, "product": "plugscribe", "channel": "stable",
            "release": "1.1.0", "published_at": "2026-12-05T00:00:00Z",
            "desktop": {"darwin-arm64": {"filename": "PlugScribe-1.1.0-macos-arm64.dmg",
                                         "url": "https://release.0ma.ai/dl/plugscribe/stable/v1.1.0/" + "c" * 64 + "/PlugScribe-1.1.0-macos-arm64.dmg",
                                         "size": 9, "sha256": "c" * 64}},
        }, seed, key_id="test")

        def opener(request, timeout=None):  # noqa: ARG001
            return FakeStream(json.dumps(payload).encode())

        self.service.update_checker = UpdateChecker(
            lambda: "0.1.0-beta.6",
            channel_provider=lambda: "beta",
            opener=opener,
            platform_key=lambda: "darwin-arm64",
            public_keys={"test": ed25519.public_key(seed)},
        )

    def wait_for_terminal(self) -> dict:
        deadline = time.time() + 5
        state = self.service.update_download_state()
        while time.time() < deadline and state["state"] in {"downloading", "launching", "restarting"}:
            time.sleep(0.01)
            state = self.service.update_download_state()
        return state

    def test_install_downloads_verifies_and_launches(self):
        self.install_available()
        result = self.service.update_install(force=True)
        self.assertTrue(result["accepted"])
        state = self.wait_for_terminal()
        self.assertEqual(state["state"], "launched")
        self.assertEqual(len(self.built), 1)
        self.assertEqual(self.built[0]["filename"], "PlugScribe-unsigned-arm64.dmg")
        self.assertEqual(len(self.launched), 1)
        self.assertTrue(str(self.launched[0]).endswith("PlugScribe-unsigned-arm64.dmg"))

    def test_install_without_update_is_rejected(self):
        from plugscribe.update_check import UpdateChecker

        self.service.update_checker = UpdateChecker(lambda: "0.1.0-beta.9", opener=lambda *a, **k: FakeStream(b"{}"), platform_key=lambda: None)
        result = self.service.update_install(force=True)
        self.assertFalse(result["accepted"])

    def test_unsigned_manifest_blocks_install(self):
        import json

        from plugscribe.update_check import UpdateChecker

        payload = {
            "schema": 1, "product": "plugscribe", "channel": "beta",
            "release": "0.1.0-beta.7", "published_at": "2026-10-13T11:23:01Z",
            "desktop": {"darwin-arm64": {"filename": "PlugScribe-unsigned-arm64.dmg",
                                         "url": "https://release.0ma.ai/dl/plugscribe/beta/v0.1.0-beta.7/" + "c" * 64 + "/PlugScribe-unsigned-arm64.dmg",
                                         "size": 9, "sha256": "c" * 64}},
        }

        def opener(request, timeout=None):  # noqa: ARG001
            return FakeStream(json.dumps(payload).encode())

        self.service.update_checker = UpdateChecker(lambda: "0.1.0-beta.6", opener=opener, platform_key=lambda: "darwin-arm64")
        result = self.service.update_install(force=True)
        self.assertFalse(result["accepted"])
        self.assertEqual(self.built, [])
        self.assertEqual(self.launched, [])

    def test_update_status_prefetches_installer_without_launching(self):
        self.install_available()
        status = self.service.update_status(force=True)
        self.assertEqual(status["state"], "available")
        self.assertIn("download", status)
        self.assertIn(status["download"]["state"], {"downloading", "ready"})
        state = self.wait_for_terminal()
        self.assertEqual(state["state"], "ready")
        self.assertEqual(len(self.built), 1)
        self.assertEqual(self.launched, [])

    def test_launch_opens_the_prepared_package_without_downloading_again(self):
        self.install_available()
        self.service.update_status(force=True)
        state = self.wait_for_terminal()
        self.assertEqual(state["state"], "ready")

        result = self.service.update_launch()
        self.assertTrue(result["accepted"])
        state = self.wait_for_terminal()
        self.assertEqual(state["state"], "launched")
        self.assertEqual(len(self.built), 1)
        self.assertEqual(len(self.launched), 1)
        self.assertTrue(str(self.launched[0]).endswith("PlugScribe-unsigned-arm64.dmg"))

    def test_launching_a_prepared_stable_build_records_the_beta_promotion(self):
        self.service.set_update_channel("beta")
        self.install_stable_available()
        self.service.update_prepare(force=True)
        self.assertEqual(self.wait_for_terminal()["state"], "ready")

        result = self.service.update_launch()
        self.assertTrue(result["accepted"])
        pending_path = self.config.app_data_dir / "updates" / "pending-channel.json"
        self.assertEqual(
            json.loads(pending_path.read_text(encoding="utf-8")),
            {"version": "1.1.0", "target_channel": "stable"},
        )

    def test_prepare_downloads_without_launching(self):
        self.install_available()
        result = self.service.update_prepare(force=True)
        self.assertTrue(result["accepted"])
        state = self.wait_for_terminal()
        self.assertEqual(state["state"], "ready")
        self.assertEqual(len(self.built), 1)
        self.assertEqual(self.launched, [])

    def test_launch_without_prepared_package_is_rejected(self):
        self.install_available()
        result = self.service.update_launch()
        self.assertFalse(result["accepted"])
        self.assertEqual(self.built, [])
        self.assertEqual(self.launched, [])

    def test_stable_install_writes_pending_promotion(self):
        self.install_stable_available()
        self.service.set_update_channel("beta")
        result = self.service.update_install(force=True)
        self.assertTrue(result["accepted"])
        state = self.wait_for_terminal()
        self.assertEqual(state["state"], "launched")
        pending = self.config.app_data_dir / "updates" / "pending-channel.json"
        self.assertTrue(pending.is_file())
        self.assertEqual(json.loads(pending.read_text())["target_channel"], "stable")

    def test_macos_update_opens_the_dmg_instead_of_swapping_the_bundle(self):
        self.install_available()
        with patch("plugscribe.update_replace.prepare_in_place_update") as replace:
            result = self.service.update_install(force=True)
            self.assertTrue(result["accepted"])
            state = self.wait_for_terminal()
        self.assertEqual(state["state"], "launched")
        replace.assert_not_called()
        self.assertEqual(len(self.launched), 1)
        self.assertTrue(str(self.launched[0]).endswith(".dmg"))

    def test_install_is_refused_while_transcribing(self):
        self.install_available()
        self.service.database.create_task({
            "id": "busy", "content_hash": "h", "original_filename": "a.mp3", "source_path": "/tmp/a.mp3",
            "source_size": 1, "source_mtime_ns": 1, "source_mtime": "2026-10-14", "discovered_at": "2026-10-14",
            "imported_at": "2026-10-14", "imported_path": "/tmp/a.mp3", "stage": "transcribing", "status": "running",
            "created_at": "2026-10-14", "updated_at": "2026-10-14",
        })
        result = self.service.update_install(force=True)
        self.assertFalse(result["accepted"])
        self.assertEqual(self.built, [])


if __name__ == "__main__":
    unittest.main()
