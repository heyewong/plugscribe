from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).parents[1] / "packaging/release/update_manifest.py"
SPEC = importlib.util.spec_from_file_location("plugscribe_update_manifest", MODULE_PATH)
assert SPEC and SPEC.loader
UPDATE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = UPDATE
SPEC.loader.exec_module(UPDATE)


def write_artifact(directory: Path, name: str, payload: bytes = b"installer-bytes") -> Path:
    path = directory / name
    path.write_bytes(payload)
    return path


class BuildNumberTests(unittest.TestCase):
    def test_beta_versions_map_to_increasing_builds(self):
        self.assertEqual(UPDATE.build_number("0.1.0-beta.6"), 6)
        self.assertEqual(UPDATE.build_number("0.1.0"), 0)
        self.assertGreater(UPDATE.build_number("0.1.0-beta.10"), UPDATE.build_number("0.1.0-beta.9"))

    def test_channel_is_derived_from_the_version(self):
        self.assertEqual(UPDATE.channel_for("0.1.0-beta.6"), "beta")
        self.assertEqual(UPDATE.channel_for("0.1.0"), "stable")

    def test_unsupported_versions_are_rejected(self):
        for version in ("beta.6", "0.1", "0.1.0-beta"):
            with self.assertRaises(UPDATE.ManifestError):
                UPDATE.build_number(version)


class RenderTests(unittest.TestCase):
    def test_render_hashes_each_artifact_and_builds_https_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            arm = write_artifact(root, "PlugScribe-unsigned-arm64.dmg", b"arm")
            x86 = write_artifact(root, "PlugScribe-unsigned-x86_64.dmg", b"intel")
            manifest = UPDATE.render(
                version="0.1.0-beta.6",
                artifacts=[
                    UPDATE.Artifact("macos", "arm64", arm, "13.0", "https://0ma.ai/plugscribe/downloads/0.1.0-beta.6"),
                    UPDATE.Artifact("macos", "x86_64", x86, "13.0", "https://0ma.ai/plugscribe/downloads/0.1.0-beta.6"),
                ],
                url_base="https://0ma.ai/plugscribe/downloads/0.1.0-beta.6",
                published_at="2026-10-13T18:00:00+00:00",
            )
            self.assertEqual(manifest["schema"], "plugscribe.update-manifest/1")
            self.assertEqual(manifest["channel"], "beta")
            self.assertEqual(manifest["build"], 6)
            self.assertIsNone(manifest["signature"])
            self.assertEqual([entry["arch"] for entry in manifest["entries"]], ["arm64", "x86_64"])
            first = manifest["entries"][0]
            self.assertEqual(first["url"], f"https://0ma.ai/plugscribe/downloads/0.1.0-beta.6/{arm.name}")
            self.assertEqual(first["size"], 3)
            self.assertEqual(first["sha256"], UPDATE.sha256_file(arm))
            self.assertIsNone(first["signature"])
            UPDATE.validate(manifest)

    def test_render_rejects_missing_files_and_plain_http(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = UPDATE.Artifact("macos", "arm64", root / "missing.dmg", "13.0", "https://0ma.ai/x")
            with self.assertRaises(UPDATE.ManifestError):
                UPDATE.render(version="0.1.0-beta.6", artifacts=[artifact], url_base="https://0ma.ai/x")

    def test_artifact_spec_parses_and_requires_keys(self):
        spec = "platform=windows,arch=x64,file=/tmp/app.exe,min_os=10"
        artifact = UPDATE.parse_artifact_spec(spec, url_base="https://0ma.ai/x")
        self.assertEqual((artifact.platform, artifact.arch, artifact.min_os), ("windows", "x64", "10"))
        with self.assertRaises(UPDATE.ManifestError):
            UPDATE.parse_artifact_spec("platform=windows,arch=x64", url_base="https://0ma.ai/x")
        with self.assertRaises(UPDATE.ManifestError):
            UPDATE.parse_artifact_spec("platform=windows,arch=x64,file", url_base="https://0ma.ai/x")

    def test_unknown_platform_or_architecture_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            file = write_artifact(Path(directory), "app.bin")
            with self.assertRaises(UPDATE.ManifestError):
                UPDATE.Artifact("linux", "x64", file, "10", "https://0ma.ai/x").to_entry()
            with self.assertRaises(UPDATE.ManifestError):
                UPDATE.Artifact("windows", "arm64", file, "10", "https://0ma.ai/x").to_entry()


class ValidateTests(unittest.TestCase):
    def valid_manifest(self) -> dict:
        return {
            "schema": "plugscribe.update-manifest/1",
            "channel": "beta",
            "version": "0.1.0-beta.6",
            "build": 6,
            "published_at": "2026-10-13T18:00:00+00:00",
            "notes": None,
            "entries": [
                {
                    "platform": "macos",
                    "arch": "arm64",
                    "min_os": "13.0",
                    "url": "https://0ma.ai/x/a.dmg",
                    "size": 10,
                    "sha256": "a" * 64,
                    "signature": None,
                }
            ],
            "signature": None,
        }

    def test_valid_manifest_passes(self):
        UPDATE.validate(self.valid_manifest())

    def test_bad_fields_are_rejected(self):
        cases = {
            "schema": "plugscribe.update-manifest/2",
            "channel": "nightly",
            "version": "0.1",
            "build": -1,
            "published_at": "",
            "entries": [],
        }
        for field, value in cases.items():
            manifest = self.valid_manifest()
            manifest[field] = value
            with self.assertRaises(UPDATE.ManifestError, msg=field):
                UPDATE.validate(manifest)

    def test_bad_entry_fields_are_rejected(self):
        mutations = [
            {"platform": "linux"},
            {"arch": "sparc"},
            {"min_os": ""},
            {"url": "http://0ma.ai/x"},
            {"size": 0},
            {"sha256": "not-a-digest"},
            {"sha256": "A" * 64},
            {"signature": 5},
        ]
        for mutation in mutations:
            manifest = self.valid_manifest()
            manifest["entries"][0].update(mutation)
            with self.assertRaises(UPDATE.ManifestError, msg=str(mutation)):
                UPDATE.validate(manifest)

    def test_duplicate_platform_arch_is_rejected(self):
        manifest = self.valid_manifest()
        manifest["entries"].append(dict(manifest["entries"][0]))
        with self.assertRaises(UPDATE.ManifestError):
            UPDATE.validate(manifest)


class MergeTests(unittest.TestCase):
    def fragment(self, platform: str, arch: str, digest: str, published_at: str) -> dict:
        return {
            "schema": "plugscribe.update-manifest/1",
            "channel": "beta",
            "version": "0.1.0-beta.6",
            "build": 6,
            "published_at": published_at,
            "notes": None,
            "entries": [
                {
                    "platform": platform,
                    "arch": arch,
                    "min_os": "13.0",
                    "url": f"https://0ma.ai/x/{arch}",
                    "size": 10,
                    "sha256": digest,
                    "signature": None,
                }
            ],
            "signature": None,
        }

    def test_merge_combines_platform_fragments(self):
        macos = self.fragment("macos", "arm64", "a" * 64, "2026-10-13T18:00:00+00:00")
        windows = self.fragment("windows", "x64", "b" * 64, "2026-10-13T18:05:00+00:00")
        merged = UPDATE.merge([macos, windows])
        self.assertEqual([(e["platform"], e["arch"]) for e in merged["entries"]],
                         [("macos", "arm64"), ("windows", "x64")])
        self.assertEqual(merged["published_at"], "2026-10-13T18:00:00+00:00")

    def test_merge_rejects_conflicting_digests_and_versions(self):
        first = self.fragment("macos", "arm64", "a" * 64, "2026-10-13T18:00:00+00:00")
        conflict = self.fragment("macos", "arm64", "c" * 64, "2026-10-13T18:00:00+00:00")
        with self.assertRaises(UPDATE.ManifestError):
            UPDATE.merge([first, conflict])
        other_version = self.fragment("windows", "x64", "b" * 64, "2026-10-13T18:00:00+00:00")
        other_version["version"] = "0.1.0-beta.7"
        with self.assertRaises(UPDATE.ManifestError):
            UPDATE.merge([first, other_version])

    def test_merge_requires_at_least_one_fragment(self):
        with self.assertRaises(UPDATE.ManifestError):
            UPDATE.merge([])


class CommandLineTests(unittest.TestCase):
    def test_render_then_merge_then_validate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dmg = write_artifact(root, "PlugScribe-unsigned-arm64.dmg")
            exe = write_artifact(root, "PlugScribe-v0.1.0-beta.6-windows-x64.exe")
            macos = root / "macos.json"
            windows = root / "windows.json"
            merged = root / "manifest.json"
            base = "https://0ma.ai/plugscribe/downloads/0.1.0-beta.6"
            self.assertEqual(UPDATE.main([
                "render", "--version", "0.1.0-beta.6", "--base-url", base,
                "--artifact", f"platform=macos,arch=arm64,file={dmg}", "--output", str(macos),
            ]), 0)
            self.assertEqual(UPDATE.main([
                "render", "--version", "0.1.0-beta.6", "--base-url", base,
                "--artifact", f"platform=windows,arch=x64,file={exe}", "--output", str(windows),
            ]), 0)
            self.assertEqual(UPDATE.main(["merge", "--input", str(macos), "--input", str(windows), "--output", str(merged)]), 0)
            self.assertEqual(UPDATE.main(["validate", str(merged)]), 0)
            payload = json.loads(merged.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["entries"]), 2)

    def test_invalid_input_returns_non_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = root / "missing.exe"
            self.assertEqual(UPDATE.main([
                "render", "--version", "0.1.0-beta.6", "--base-url", "https://0ma.ai/x",
                "--artifact", f"platform=windows,arch=x64,file={missing}",
                "--output", str(root / "out.json"),
            ]), 1)
            self.assertEqual(UPDATE.main(["validate", str(root / "does-not-exist.json")]), 1)


if __name__ == "__main__":
    unittest.main()
