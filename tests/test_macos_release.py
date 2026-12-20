from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).parents[1] / "packaging/macos/release_self_use.py"
SPEC = importlib.util.spec_from_file_location("plugscribe_macos_release", MODULE_PATH)
assert SPEC and SPEC.loader
RELEASE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RELEASE)


class MacOSReleaseTests(unittest.TestCase):
    def test_release_name_and_readme_are_stable(self):
        self.assertEqual(RELEASE.release_name("1.2.3"), "PlugScribe-v1.2.3-macos-arm64")
        self.assertEqual(RELEASE.release_name("0.1.0-beta.1"), "PlugScribe-v0.1.0-beta.1-macos-arm64")
        readme = RELEASE.render_readme("1.2.3")
        self.assertIn("PlugScribe 1.2.3", readme)
        self.assertIn("Application Support/PlugScribe", readme)
        self.assertIn("whisper-cli", readme)

    def test_release_artifacts_include_version_and_readable_architecture(self):
        self.assertEqual(RELEASE.dmg_name("0.1.0-beta.10"), "PlugScribe-0.1.0-beta.10-macos-arm64.dmg")
        self.assertEqual(RELEASE.dmg_name("0.1.0-beta.10", "x86_64"), "PlugScribe-0.1.0-beta.10-macos-intel.dmg")

    def test_sha256_file_matches_stdlib(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "artifact"
            path.write_bytes(b"plugscribe-release")
            expected = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(RELEASE.sha256_file(path), expected)

    def test_woodpecker_macos_pipeline_is_private_and_fail_closed(self):
        root = Path(__file__).parents[1]
        workflow = (root / ".woodpecker/macos-test-and-package.yml").read_text(encoding="utf-8")
        script = (root / "packaging/macos/ci.sh").read_text(encoding="utf-8")
        preparation = (root / "packaging/macos/prepare_dependencies.py").read_text(encoding="utf-8")
        manifest = json.loads((root / "packaging/macos/dependency_manifest.json").read_text(encoding="utf-8"))

        self.assertIn("platform: darwin/arm64", workflow)
        self.assertIn("plugin-git", workflow)
        self.assertIn("partial: false", workflow)
        self.assertIn("tags: true", workflow)
        self.assertIn("lfs: false", workflow)
        self.assertIn("packaging/macos/ci.sh", workflow)
        self.assertNotIn("gitea_token", workflow.lower())
        self.assertIn("set -euo pipefail", script)
        self.assertIn("CI_COMMIT_SHA", script)
        self.assertIn("CI_PIPELINE_NUMBER", script)
        self.assertIn("npm --prefix frontend run lint", script)
        self.assertIn("unittest discover", script)
        # The release gate and the candidate report moved into the staging step;
        # the build script keeps no copy of either.
        staging = (root / "packaging/macos/stage_candidate.py").read_text(encoding="utf-8")
        self.assertIn("audit_release.py", staging)
        self.assertIn("--verify-dmg", staging)
        self.assertIn("RELEASE-CANDIDATE.json", staging)
        self.assertIn("stage_candidate.py", script)
        self.assertNotIn("audit_release.py", script)
        self.assertIn('ARTIFACT_DIR="$ARTIFACT_ROOT/macos/', script)
        self.assertIn("PLUGSCRIBE_CI_ARTIFACTS", script)
        self.assertIn("PLUGSCRIBE_WORK_ROOT", script)
        self.assertNotIn('$HOME/plugscribe-ci-artifacts', script)
        self.assertIn("PLUGSCRIBE_MACOS_BUILD_DEPS", workflow)
        self.assertIn("PLUGSCRIBE_NODE_BIN_DIR", workflow)
        self.assertIn("Node.js 20.19 or newer is required", script)
        # The build step must not touch the protected release token: otherwise
        # every push pipeline would be rejected before it runs.
        self.assertNotIn("publish_forgejo_release.sh", script)
        # The clone carries its own read-only secret; the protected release token
        # stays confined to the tag-gated publish step.
        self.assertIn("from_secret: plugscribe_clone_token", workflow)
        self.assertIn("upload-macos-installers-to-forgejo", workflow)
        before, _, after = workflow.partition("upload-macos-installers-to-forgejo")
        self.assertNotIn("publish_forgejo_release.sh", before)
        self.assertNotIn("from_secret: forgejo_release_token", before)
        self.assertIn("from_secret: forgejo_release_token", after)
        self.assertIn("event: [tag]", after)
        self.assertIn("PLUGSCRIBE_MACOS_BUILD_DEPS", preparation)
        self.assertIn("SHA256 mismatch", preparation)
        self.assertEqual(
            set(manifest["files"]),
            {"ffmpeg", "ffprobe", "whisper-cli", "LICENSES.txt", "RUNTIME_NOTICE.txt"},
        )
        self.assertTrue(all(len(value) == 64 for value in manifest["files"].values()))

    def test_macos_pipeline_builds_and_publishes_both_architectures(self):
        root = Path(__file__).parents[1]
        script = (root / "packaging/macos/ci.sh").read_text(encoding="utf-8")
        workflow = (root / ".woodpecker/macos-test-and-package.yml").read_text(encoding="utf-8")
        publisher = (root / "packaging/macos/publish_forgejo_release.sh").read_text(encoding="utf-8")
        manifest = json.loads((root / "packaging/macos/dependency_manifest_x86_64.json").read_text(encoding="utf-8"))

        self.assertIn("for arch in arm64 x86_64", script)
        self.assertIn("prepare_dependencies.py --architecture \"$arch\"", script)
        self.assertIn("--architecture \"$arch\"", script)
        # Asset names come from release_self_use.dmg_name() (covered above), not
        # from a second copy of the naming rule inside the shell script.
        self.assertNotIn("macos-intel.dmg", script)
        self.assertIn("stage_candidate.py", script)
        # Publishing moved to a tag-gated step that hands both DMGs to the
        # publisher; the build script only stages them.
        self.assertNotIn("publish_forgejo_release.sh", script)
        self.assertIn("publish_forgejo_release.sh", workflow)
        # Woodpecker substitutes $VAR at compile time, so the workflow must
        # not compute shell paths; the publisher owns versioned asset names.
        self.assertNotIn("${VERSION}", workflow)
        self.assertIn("PlugScribe-${VERSION}-macos-arm64.dmg", publisher)
        self.assertIn("PlugScribe-${VERSION}-macos-intel.dmg", publisher)
        self.assertIn("PLUGSCRIBE_MACOS_BUILD_DEPS_X86_64", workflow)
        self.assertIn("PLUGSCRIBE_RELEASE_ASSETS", publisher)
        self.assertEqual(manifest["architecture"], "x86_64")
        self.assertEqual(
            set(manifest["files"]),
            {"ffmpeg", "ffprobe", "whisper-cli", "LICENSES.txt", "RUNTIME_NOTICE.txt"},
        )
        self.assertTrue(all(len(value) == 64 for value in manifest["files"].values()))

    def test_prepare_dependencies_selects_cache_and_destination_per_architecture(self):
        PREP_PATH = Path(__file__).parents[1] / "packaging/macos/prepare_dependencies.py"
        spec = importlib.util.spec_from_file_location("plugscribe_prepare_deps", PREP_PATH)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.DEFAULTS["arm64"]["destination"], "local-runtime-candidate")
        self.assertEqual(module.DEFAULTS["x86_64"]["destination"], "local-runtime-candidate-x86_64")
        self.assertEqual(module.DEFAULTS["arm64"]["cache_env"], "PLUGSCRIBE_MACOS_BUILD_DEPS")
        self.assertEqual(module.DEFAULTS["x86_64"]["cache_env"], "PLUGSCRIBE_MACOS_BUILD_DEPS_X86_64")


if __name__ == "__main__":
    unittest.main()
