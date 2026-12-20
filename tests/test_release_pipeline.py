#!/usr/bin/env python3
"""Tests for the tag-only aggregate release workflow."""

from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "release"))

from publish_release import (  # noqa: E402
    CHECKSUM_NAME,
    ReleasePublishError,
    checksum_text,
    installer_names,
    publish_release,
    release_channel,
)

COMMIT = "a" * 40
TAG = "v1.2.3"
VERSION = "1.2.3"


class FakeForgejo:
    def __init__(self, tag: str, installers: dict[str, bytes]):
        self.tag = tag
        self.files = dict(installers)
        self.uploads: list[str] = []
        self.release = {
            "id": 42,
            "tag_name": tag,
            "assets": [
                {
                    "name": name,
                    "size": len(data),
                    "browser_download_url": f"https://forgejo.example/{name}",
                }
                for name, data in installers.items()
            ],
        }

    def get_release_by_tag(self, tag: str):
        return self.release if tag == self.tag else None

    def download_asset(self, asset, dest: Path):
        data = self.files[asset["name"]]
        dest.write_bytes(data)
        return len(data), hashlib.sha256(data).hexdigest()

    def upload_asset(self, release_id: int, path: Path, name: str):
        data = path.read_bytes()
        self.files[name] = data
        self.release["assets"].append(
            {
                "name": name,
                "size": len(data),
                "browser_download_url": f"https://forgejo.example/{name}",
            }
        )
        self.uploads.append(name)


class FakeGithub:
    def __init__(self):
        self.release = None
        self.created: list[dict] = []
        self.uploads: list[str] = []
        self.published = False

    def get_release_by_tag(self, tag: str):
        return self.release if self.release and self.release["tag_name"] == tag else None

    def get_release(self, release_id: int):
        return self.release if self.release and self.release.get("id") == release_id else None

    def create_release(self, *, tag, commit, name, body, prerelease, draft=False):
        self.created.append(
            {"tag": tag, "commit": commit, "name": name, "body": body,
             "prerelease": prerelease, "draft": draft}
        )
        self.release = {
            "id": 77,
            "tag_name": tag,
            "assets": [],
            "draft": draft,
            "upload_url": "https://uploads.example/repos/o/r/releases/77/assets{?name,label}",
        }
        return self.release

    def publish_release(self, release_id: int):
        assert self.release and self.release["id"] == release_id
        self.release["draft"] = False
        self.published = True
        return self.release

    def upload_asset(self, release, path: Path, name: str):
        data = path.read_bytes()
        asset = {
            "name": name,
            "size": len(data),
            "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        }
        release["assets"].append(asset)
        self.uploads.append(name)
        return asset


def installers() -> dict[str, bytes]:
    return {name: ("payload:" + name).encode() for name in installer_names(VERSION)}


class ReleasePublishTests(unittest.TestCase):
    def run_publish(self, forgejo, github):
        with tempfile.TemporaryDirectory() as directory:
            return publish_release(
                tag=TAG, commit=COMMIT, forgejo=forgejo, github=github, workdir=Path(directory)
            )

    def test_publishes_checksum_to_forgejo_and_mirrors_all_assets_to_github(self):
        forgejo = FakeForgejo(TAG, installers())
        github = FakeGithub()
        result = self.run_publish(forgejo, github)

        self.assertEqual(forgejo.uploads, [CHECKSUM_NAME])
        self.assertEqual(len(github.created), 1)
        self.assertFalse(github.created[0]["prerelease"])
        self.assertTrue(github.created[0]["draft"])
        self.assertTrue(github.published)
        self.assertFalse(github.release["draft"])
        self.assertEqual(github.created[0]["tag"], TAG)
        self.assertEqual(github.created[0]["commit"], COMMIT)
        self.assertEqual(
            set(github.uploads), set(installer_names(VERSION)) | {CHECKSUM_NAME}
        )

        sums = forgejo.files[CHECKSUM_NAME].decode("utf-8")
        expected = "".join(
            f"{hashlib.sha256(data).hexdigest()}  {name}\n"
            for name, data in installers().items()
        )
        self.assertEqual(sums, expected)
        self.assertEqual(len(result["assets"]), 4)
        self.assertEqual(result["tag"], TAG)

    def test_second_run_is_idempotent(self):
        forgejo = FakeForgejo(TAG, installers())
        github = FakeGithub()
        self.run_publish(forgejo, github)
        uploads = list(github.uploads)
        self.run_publish(forgejo, github)
        self.assertEqual(github.uploads, uploads)
        self.assertEqual(forgejo.uploads, [CHECKSUM_NAME])

    def test_existing_github_asset_with_different_bytes_is_rejected(self):
        forgejo = FakeForgejo(TAG, installers())
        github = FakeGithub()
        self.run_publish(forgejo, github)
        github.release["assets"][0]["digest"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(ReleasePublishError, "different bytes"):
            self.run_publish(forgejo, github)

    def test_missing_forgejo_installer_is_rejected(self):
        files = installers()
        files.pop(installer_names(VERSION)[1])
        with self.assertRaisesRegex(ReleasePublishError, "missing installer"):
            self.run_publish(FakeForgejo(TAG, files), FakeGithub())

    def test_missing_forgejo_release_is_rejected(self):
        with self.assertRaisesRegex(ReleasePublishError, "Forgejo Release for"):
            self.run_publish(FakeForgejo("v9.9.9", installers()), FakeGithub())

    def test_conflicting_forgejo_checksum_is_not_overwritten(self):
        forgejo = FakeForgejo(TAG, installers())
        forgejo.files[CHECKSUM_NAME] = b"stale checksum\n"
        forgejo.release["assets"].append(
            {
                "name": CHECKSUM_NAME,
                "size": len(forgejo.files[CHECKSUM_NAME]),
                "browser_download_url": "https://forgejo.example/SHA256SUMS.txt",
            }
        )
        with self.assertRaisesRegex(ReleasePublishError, "different SHA256SUMS.txt"):
            self.run_publish(forgejo, FakeGithub())

    def test_invalid_tag_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ReleasePublishError, "release tag is required"):
                publish_release(
                    tag="main",
                    commit=COMMIT,
                    forgejo=FakeForgejo("main", installers()),
                    github=FakeGithub(),
                    workdir=Path(directory),
                )

    def test_checksum_text_uses_installer_order(self):
        names = installer_names(VERSION)
        records = {name: (1, f"{index:064x}") for index, name in enumerate(names)}
        self.assertEqual(
            checksum_text(records, names),
            "".join(f"{index:064x}  {name}\n" for index, name in enumerate(names)),
        )

    def test_release_channel(self):
        self.assertEqual(release_channel("v1.2.3"), "stable")
        self.assertEqual(release_channel("v0.1.0-beta.13"), "beta")


class ReleaseWorkflowShapeTests(unittest.TestCase):
    """The Woodpecker config encodes the trigger and fan-in contract."""

    def workflow(self, name: str) -> str:
        return (ROOT / ".woodpecker" / name).read_text(encoding="utf-8")

    def trigger_line(self, text: str) -> str:
        lines = text.splitlines()
        index = next(i for i, line in enumerate(lines) if line.strip() == "when:")
        return lines[index + 1].strip()

    def test_installer_workflows_no_longer_run_on_push(self):
        for name in ("macos-test-and-package.yml", "windows-test-and-package.yml"):
            workflow = self.workflow(name)
            self.assertEqual(self.trigger_line(workflow), "- event: [manual, tag]")
            self.assertNotIn("push", self.trigger_line(workflow))

    def test_release_workflow_waits_for_both_packaging_workflows(self):
        workflow = self.workflow("release.yml")
        self.assertEqual(self.trigger_line(workflow), "- event: tag")
        self.assertIn("depends_on:", workflow)
        depends = workflow.partition("depends_on:")[2].partition("labels:")[0]
        self.assertIn("macos-test-and-package", depends)
        self.assertIn("windows-test-and-package", depends)
        self.assertIn("packaging/release/publish_release.py", workflow)
        self.assertIn("from_secret: github_release_token", workflow)
        self.assertIn("from_secret: forgejo_release_token", workflow)

    def test_release_workflow_does_not_trigger_on_manual(self):
        if (ROOT / ".woodpecker" / "release.yml").exists():
            workflow = self.workflow("release.yml")
            when_block = workflow.partition("when:")[2].partition("depends_on:")[0]
            self.assertNotIn("manual", when_block)


if __name__ == "__main__":
    unittest.main()
