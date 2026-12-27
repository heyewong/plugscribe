from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).parents[1] / "packaging/update/update_manifest.py"
SPEC = importlib.util.spec_from_file_location("plugscribe_update_manifest", MODULE_PATH)
assert SPEC and SPEC.loader
UPDATE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = UPDATE
SPEC.loader.exec_module(UPDATE)

RELEASE = "0.1.0-beta.6"


def write_installer(directory: Path, name: str, payload: bytes = b"installer-bytes") -> Path:
    path = directory / name
    path.write_bytes(payload)
    return path


class BuildTests(unittest.TestCase):
    def test_build_matches_public_contract_with_content_addressed_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            arm = write_installer(root, "PlugScribe-unsigned-arm64.dmg", b"arm")
            x86 = write_installer(root, "PlugScribe-unsigned-x86_64.dmg", b"intel")
            win = write_installer(root, f"PlugScribe-{RELEASE}-windows-x64.exe", b"win")
            manifest = UPDATE.build_manifest(
                release=RELEASE,
                desktop={"darwin-arm64": arm, "darwin-x86_64": x86, "windows-x64": win},
                published_at="2026-10-13T11:23:01Z",
            )
            self.assertEqual(set(manifest), {"schema", "product", "channel", "release", "published_at", "desktop"})
            self.assertEqual((manifest["schema"], manifest["product"], manifest["channel"]), (1, "plugscribe", "beta"))
            self.assertEqual(manifest["published_at"], "2026-10-13T11:23:01Z")
            self.assertEqual(set(manifest["desktop"]), {"darwin-arm64", "darwin-x86_64", "windows-x64"})
            entry = manifest["desktop"]["darwin-arm64"]
            self.assertEqual(entry["sha256"], UPDATE.sha256_file(arm))
            self.assertEqual(entry["size"], 3)
            self.assertEqual(
                entry["url"],
                f"https://release.0ma.ai/artifacts/plugscribe/desktop/darwin-arm64/v{RELEASE}/"
                f"{UPDATE.sha256_file(arm)}/{arm.name}",
            )
            UPDATE.validate(manifest)

    def test_default_published_at_is_utc_seconds(self):
        with tempfile.TemporaryDirectory() as directory:
            dmg = write_installer(Path(directory), "PlugScribe-unsigned-arm64.dmg")
            manifest = UPDATE.build_manifest(release=RELEASE, desktop={"darwin-arm64": dmg})
            self.assertRegex(manifest["published_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_stable_channel_uses_the_same_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            dmg = write_installer(Path(directory), "PlugScribe-1.1.0-macos-arm64.dmg")
            manifest = UPDATE.build_manifest(
                release="1.1.0",
                desktop={"darwin-arm64": dmg},
                channel="stable",
            )
            self.assertEqual(manifest["channel"], "stable")
            self.assertEqual(manifest["release"], "1.1.0")
            self.assertIn(
                "/artifacts/plugscribe/desktop/darwin-arm64/v1.1.0/",
                manifest["desktop"]["darwin-arm64"]["url"],
            )
            UPDATE.validate(manifest, channel="stable")
            with self.assertRaises(UPDATE.ManifestError):
                UPDATE.validate(manifest, channel="beta")

    def test_unsupported_platform_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            linux = Path(directory) / "app.AppImage"
            linux.write_bytes(b"x")
            with self.assertRaises(UPDATE.ManifestError):
                UPDATE.build_manifest(release=RELEASE, desktop={"linux-x64": linux})


class ValidateTests(unittest.TestCase):
    def valid(self) -> dict:
        digest = "a" * 64
        return {
            "schema": 1,
            "product": "plugscribe",
            "channel": "beta",
            "release": RELEASE,
            "published_at": "2026-10-13T11:23:01Z",
            "desktop": {
                "darwin-arm64": {
                    "filename": "PlugScribe-unsigned-arm64.dmg",
                    "url": (
                        f"https://release.0ma.ai/artifacts/plugscribe/desktop/darwin-arm64/"
                        f"v{RELEASE}/{digest}/PlugScribe-unsigned-arm64.dmg"
                    ),
                    "size": 10,
                    "sha256": digest,
                }
            },
        }

    def test_valid_passes(self):
        UPDATE.validate(self.valid())

    def test_top_level_mutations_are_rejected(self):
        cases = [
            lambda m: m.update(extra=1),
            lambda m: m.pop("desktop"),
            lambda m: m.update(schema=2),
            lambda m: m.update(product="wxark"),
            lambda m: m.update(channel="stable"),
            lambda m: m.update(release="0.1.0"),
            lambda m: m.update(release="v0.1.0-beta.6"),
            lambda m: m.update(published_at="2026-10-13T11:23:01+00:00"),
            lambda m: m.update(published_at="2026-10-13T11:23:01.5Z"),
            lambda m: m.update(desktop={}),
        ]
        for mutate in cases:
            manifest = self.valid()
            mutate(manifest)
            with self.assertRaises(UPDATE.ManifestError):
                UPDATE.validate(manifest)

    def test_platform_filename_and_url_rules(self):
        digest = "b" * 64
        base = self.valid()
        base["desktop"]["windows-x64"] = {
            "filename": f"PlugScribe-{RELEASE}-windows-x64.exe",
            "url": (
                f"https://release.0ma.ai/artifacts/plugscribe/desktop/windows-x64/"
                f"v{RELEASE}/{digest}/PlugScribe-{RELEASE}-windows-x64.exe"
            ),
            "size": 5,
            "sha256": digest,
        }
        UPDATE.validate(base)
        # A DMG name on the Windows platform and an EXE name on macOS are both invalid.
        for platform, filename in (("windows-x64", "installer.dmg"), ("darwin-arm64", "installer.exe")):
            manifest = self.valid()
            entry = manifest["desktop"].get(platform) or manifest["desktop"]["darwin-arm64"]
            entry["filename"] = filename
            entry["url"] = (
                f"https://release.0ma.ai/artifacts/plugscribe/desktop/{platform}/"
                f"v{RELEASE}/{entry['sha256']}/{filename}"
            )
            if platform == "windows-x64":
                manifest["desktop"]["windows-x64"] = entry
            with self.assertRaises(UPDATE.ManifestError, msg=f"{platform} {filename}"):
                UPDATE.validate(manifest)

    def test_url_must_match_platform_digest_and_filename(self):
        digest = "a" * 64
        mutations = [
            f"https://release.0ma.ai/artifacts/plugscribe/desktop/darwin-arm64/v0.1.0-beta.5/{digest}/PlugScribe-unsigned-arm64.dmg",
            f"https://release.0ma.ai/artifacts/plugscribe/desktop/darwin-arm64/v{RELEASE}/{digest}/other.dmg",
            f"http://release.0ma.ai/artifacts/plugscribe/desktop/darwin-arm64/v{RELEASE}/{digest}/PlugScribe-unsigned-arm64.dmg",
            f"https://release.0ma.ai/artifacts/plugscribe/desktop/darwin-arm64/v{RELEASE}/{'c' * 64}/PlugScribe-unsigned-arm64.dmg",
            f"https://release.0ma.ai/artifacts/plugscribe/desktop/darwin-x86_64/v{RELEASE}/{digest}/PlugScribe-unsigned-arm64.dmg",
        ]
        for url in mutations:
            manifest = self.valid()
            manifest["desktop"]["darwin-arm64"]["url"] = url
            with self.assertRaises(UPDATE.ManifestError, msg=url):
                UPDATE.validate(manifest)

    def test_legacy_content_addressed_url_stays_valid(self):
        manifest = self.valid()
        entry = manifest["desktop"]["darwin-arm64"]
        entry["url"] = (
            f"https://release.0ma.ai/dl/plugscribe/beta/v{RELEASE}/"
            f"{entry['sha256']}/{entry['filename']}"
        )
        UPDATE.validate(manifest)

    def test_large_payload_requires_content_addressed_url(self):
        manifest = self.valid()
        entry = manifest["desktop"]["darwin-arm64"]
        entry["size"] = UPDATE.CONTENT_ADDRESSED_MIN_BYTES + 1
        # The content-addressed form stays valid at any size.
        UPDATE.validate(manifest)
        # The legacy (digest-less) form must be rejected once the payload is large.
        entry["url"] = f"https://release.0ma.ai/dl/plugscribe/beta/v{RELEASE}/{entry['filename']}"
        with self.assertRaises(UPDATE.ManifestError):
            UPDATE.validate(manifest)

    def test_small_payload_accepts_legacy_url(self):
        manifest = self.valid()
        entry = manifest["desktop"]["darwin-arm64"]
        entry["url"] = f"https://release.0ma.ai/dl/plugscribe/beta/v{RELEASE}/{entry['filename']}"
        UPDATE.validate(manifest)

    def test_bad_entry_fields_are_rejected(self):
        mutations = [{"size": 0}, {"size": True}, {"sha256": "A" * 64}, {"sha256": "short"}, {"filename": "../evil.dmg"}]
        for mutation in mutations:
            manifest = self.valid()
            manifest["desktop"]["darwin-arm64"].update(mutation)
            with self.assertRaises(UPDATE.ManifestError, msg=str(mutation)):
                UPDATE.validate(manifest)


class ParseSpecTests(unittest.TestCase):
    def test_valid_spec(self):
        with tempfile.TemporaryDirectory() as directory:
            dmg = write_installer(Path(directory), "PlugScribe-unsigned-x86_64.dmg")
            platform, path = UPDATE.parse_desktop_spec(f"darwin-x86_64={dmg}")
            self.assertEqual(platform, "darwin-x86_64")
            self.assertEqual(path, dmg)

    def test_invalid_specs_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            dmg = write_installer(Path(directory), "PlugScribe-unsigned-arm64.dmg")
            for spec in ("darwin-arm64", "linux-x64=" + str(dmg), f"darwin-arm64={Path(directory) / 'missing.dmg'}"):
                with self.assertRaises(UPDATE.ManifestError, msg=spec):
                    UPDATE.parse_desktop_spec(spec)


class CommandLineTests(unittest.TestCase):
    def test_render_then_validate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            arm = write_installer(root, "PlugScribe-unsigned-arm64.dmg")
            win = write_installer(root, f"PlugScribe-{RELEASE}-windows-x64.exe")
            output = root / "release.json"
            self.assertEqual(UPDATE.main([
                "render", "--release", RELEASE,
                "--desktop", f"darwin-arm64={arm}",
                "--desktop", f"windows-x64={win}",
                "--published-at", "2026-10-13T11:23:01Z",
                "--output", str(output),
            ]), 0)
            self.assertEqual(UPDATE.main(["validate", str(output)]), 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(set(payload["desktop"]), {"darwin-arm64", "windows-x64"})

    def test_invalid_input_returns_non_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(UPDATE.main([
                "render", "--release", RELEASE,
                "--desktop", f"darwin-arm64={root / 'missing.dmg'}",
                "--output", str(root / "out.json"),
            ]), 1)
            self.assertEqual(UPDATE.main(["validate", str(root / "absent.json")]), 1)


if __name__ == "__main__":
    unittest.main()
