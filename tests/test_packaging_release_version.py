"""One release version, one source: the resolver and the staging gate."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import release_version  # noqa: E402


def load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


STAGING = load("plugscribe_stage_candidate", "packaging/macos/stage_candidate.py")

LANES = (
    "packaging/macos/ci.sh",
    "packaging/macos/release_self_use.py",
    "packaging/windows/ci.ps1",
    "packaging/windows/build.ps1",
    "packaging/windows/installer.iss",
)
VERSION_LITERAL = re.compile(r"\d+\.\d+\.\d+-[A-Za-z]+\.\d+")
PASSING_GATE = SimpleNamespace(returncode=0)


class ResolveVersionTests(unittest.TestCase):
    def test_explicit_version_wins_over_tag_and_git(self):
        self.assertEqual(
            release_version.resolve("0.1.0-beta.12", "v0.1.0-beta.11", lambda: "v0.1.0-beta.9"),
            "0.1.0-beta.12",
        )

    def test_tag_is_used_when_no_explicit_version_is_given(self):
        self.assertEqual(release_version.resolve(None, "v0.1.0-beta.12"), "0.1.0-beta.12")

    def test_newest_reachable_tag_labels_a_push_build(self):
        self.assertEqual(release_version.resolve(None, "", lambda: "v0.1.0-beta.11"), "0.1.0-beta.11")

    def test_stable_version_is_accepted(self):
        self.assertEqual(release_version.resolve("1.2.3"), "1.2.3")

    def test_malformed_version_is_rejected(self):
        for value in ("0.1.0-", "v1", "1.2.3.4", "01.2.3", "1.2.3-beta.01"):
            with self.subTest(value=value):
                with self.assertRaises(release_version.VersionError):
                    release_version.resolve(value, None, lambda: "v9.9.9")

    def test_semver_prerelease_and_build_metadata_are_accepted(self):
        self.assertEqual(release_version.resolve("1.2.3-rc.1", None), "1.2.3-rc.1")
        self.assertEqual(release_version.resolve("v1.2.3-beta.2+sha.abc", None), "1.2.3-beta.2+sha.abc")

    def test_newest_tag_uses_semver_precedence_not_listing_order(self):
        result = SimpleNamespace(
            returncode=0,
            stdout="v0.1.0-beta.9\nv0.1.0-beta.11\nv0.1.0-beta.10\nv0.1.0\n",
            stderr="",
        )
        self.assertEqual(release_version.newest_tag(lambda *args, **kwargs: result), "v0.1.0")

    def test_newest_tag_ignores_non_semver_tags(self):
        result = SimpleNamespace(
            returncode=0,
            stdout="v0.1.0-beta.9\nvnext\nrelease-notes\nv0.1.0-beta.11\n",
            stderr="",
        )
        self.assertEqual(release_version.newest_tag(lambda *args, **kwargs: result), "v0.1.0-beta.11")

    def test_missing_tag_fails_instead_of_inventing_a_version(self):
        with self.assertRaises(release_version.VersionError) as caught:
            release_version.resolve(None, "", lambda: None)
        self.assertIn("--version", str(caught.exception))

    def test_unreachable_git_repository_returns_none(self):
        with patch.object(
            release_version.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=128, stdout="", stderr=""),
        ):
            self.assertIsNone(release_version.newest_tag())


class PackagingLaneTests(unittest.TestCase):
    def test_windows_installer_uses_the_canonical_artifact_name(self):
        expectations = {
            "packaging/windows/build.ps1": '"PlugScribe-$Version-windows-x64.exe"',
            "packaging/windows/ci.ps1": '"PlugScribe-$Version-windows-x64.exe"',
            "packaging/windows/installer.iss": "OutputBaseFilename=PlugScribe-{#AppVersion}-windows-x64",
            "packaging/windows/publish_forgejo_release.ps1": '"PlugScribe-$Version-windows-x64.exe"',
        }
        for relative, expected in expectations.items():
            with self.subTest(lane=relative):
                self.assertIn(expected, (ROOT / relative).read_text(encoding="utf-8"))

    def test_no_lane_carries_its_own_release_version(self):
        for relative in LANES:
            with self.subTest(lane=relative):
                text = (ROOT / relative).read_text(encoding="utf-8")
                self.assertIsNone(VERSION_LITERAL.search(text), f"{relative} hardcodes a release version")

    def test_both_platforms_resolve_the_version_from_the_shared_resolver(self):
        for relative in ("packaging/macos/ci.sh", "packaging/windows/ci.ps1", "packaging/windows/build.ps1"):
            with self.subTest(lane=relative):
                self.assertIn("release_version.py", (ROOT / relative).read_text(encoding="utf-8"))

    def test_installer_fails_closed_without_a_supplied_version(self):
        text = (ROOT / "packaging/windows/installer.iss").read_text(encoding="utf-8")
        self.assertIn("#error", text)
        self.assertIsNone(VERSION_LITERAL.search(text))


class StageCandidateTests(unittest.TestCase):
    VERSION = "0.1.0-beta.12"

    def _release(self, root: Path, architecture: str = "arm64") -> Path:
        release = root / f"PlugScribe-v{self.VERSION}-macos-{architecture}"
        (release / "PlugScribe.app" / "Contents").mkdir(parents=True)
        dmg = release / f"PlugScribe-{self.VERSION}-macos-arm64.dmg"
        dmg.write_bytes(b"installer-bytes")
        digest = hashlib.sha256(dmg.read_bytes()).hexdigest()
        (release / "SHA256SUMS.txt").write_text(
            f"# Verify with: shasum -a 256 -c SHA256SUMS.txt\n{digest}  {dmg.name}\n", encoding="utf-8"
        )
        (release / "README.txt").write_text("readme", encoding="utf-8")
        (release / "THIRD_PARTY_NOTICES.txt").write_text("notices", encoding="utf-8")
        (release / "RELEASE_MANIFEST.json").write_text(json.dumps({
            "version": self.VERSION,
            "architecture": architecture,
            "artifacts": {"dmg": dmg.name, "dmg_sha256": digest, "dmg_bytes": dmg.stat().st_size},
        }), encoding="utf-8")
        return release

    def _stage(self, root: Path, **overrides):
        arguments = {
            "version": self.VERSION,
            "architectures": ["arm64"],
            "release_root": root,
            "artifact_dir": root / "artifacts",
            "pipeline": "42",
            "commit": "A" * 40,
        }
        arguments.update(overrides)
        return STAGING.stage(**arguments)

    def test_staging_copies_verified_artifacts_and_writes_the_report(self):
        with patch.object(STAGING.subprocess, "run", return_value=PASSING_GATE):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self._release(root)
                report = self._stage(root, event="tag", tag=f"v{self.VERSION}")
                artifacts = root / "artifacts"
                self.assertTrue((artifacts / f"PlugScribe-{self.VERSION}-macos-arm64.dmg").is_file())
                self.assertTrue((artifacts / "arm64" / "RELEASE_MANIFEST.json").is_file())
                written = json.loads((artifacts / "RELEASE-CANDIDATE.json").read_text(encoding="utf-8"))
                self.assertEqual(written, report)
                self.assertEqual(written["audit"], "passed")
                self.assertEqual(written["version"], self.VERSION)
                self.assertEqual(written["pipeline"], "42")
                self.assertEqual(written["commit"], "A" * 40)
                self.assertEqual(written["tag"], f"v{self.VERSION}")
                self.assertEqual(written["artifacts"][0]["platform"], "darwin/arm64")
                self.assertEqual(written["artifacts"][0]["bytes"], len(b"installer-bytes"))

    def test_staging_rejects_a_dmg_whose_bytes_changed(self):
        with patch.object(STAGING.subprocess, "run", return_value=PASSING_GATE):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                release = self._release(root)
                (release / f"PlugScribe-{self.VERSION}-macos-arm64.dmg").write_bytes(b"tampered")
                with self.assertRaises(STAGING.StageError) as caught:
                    self._stage(root, commit="B" * 40)
                self.assertIn("manifest dmg_sha256", str(caught.exception))

    def test_staging_rejects_a_checksum_file_that_does_not_match(self):
        with patch.object(STAGING.subprocess, "run", return_value=PASSING_GATE):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                release = self._release(root)
                (release / "SHA256SUMS.txt").write_text("0" * 64 + f"  PlugScribe-{self.VERSION}-macos-arm64.dmg\n", encoding="utf-8")
                with self.assertRaises(STAGING.StageError) as caught:
                    self._stage(root, commit="D" * 40)
                self.assertIn("does not record", str(caught.exception))

    def test_staging_fails_when_the_release_gate_fails(self):
        with patch.object(STAGING.subprocess, "run", return_value=SimpleNamespace(returncode=1)):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self._release(root)
                with self.assertRaises(STAGING.StageError) as caught:
                    self._stage(root, commit="C" * 40)
                self.assertIn("release gate failed", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
