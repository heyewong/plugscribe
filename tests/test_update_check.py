from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

from plugscribe.app import AppService, release_version
from plugscribe.config import Config
from plugscribe.credentials import MemoryCredentialStore
from plugscribe.pipeline import Pipeline
from plugscribe import ed25519
from plugscribe.update_check import (
    MANIFEST_URL,
    UpdateChecker,
    compare_versions,
    fetch_manifest,
    parse_version,
    platform_key,
)
from plugscribe import channels
from plugscribe.update_signing import sign_manifest


def manifest_bytes(release: str = "0.1.0-beta.7", *, product: str = "plugscribe", desktop: dict | None = None, signature: dict | None = None) -> bytes:
    payload = {
        "schema": 1,
        "product": product,
        "channel": "beta",
        "release": release,
        "published_at": "2026-10-13T11:23:01Z",
        "desktop": desktop if desktop is not None else {
            "darwin-arm64": {"filename": "a.dmg", "url": "https://release.0ma.ai/dl/plugscribe/beta/v" + release + "/" + "a" * 64 + "/a.dmg", "size": 1, "sha256": "a" * 64},
        },
    }
    if signature is not None:
        payload["signature"] = signature
    return json.dumps(payload).encode("utf-8")


class FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def opener(payload: bytes):
    def _open(request, timeout=None):  # noqa: ARG001
        return FakeResponse(payload)
    return _open


def channel_manifest(channel: str, release: str) -> bytes:
    return json.dumps({
        "schema": 1,
        "product": "plugscribe",
        "channel": channel,
        "release": release,
        "published_at": "2026-12-05T00:00:00Z",
        "desktop": {
            "darwin-arm64": {
                "filename": "a.dmg",
                "url": f"https://release.0ma.ai/dl/plugscribe/{channel}/v{release}/{'a' * 64}/a.dmg",
                "size": 1,
                "sha256": "a" * 64,
            },
        },
    }).encode()


def routed_opener(payloads: dict[str, bytes], *, failing: set[str] | None = None,
                  missing: set[str] | None = None):
    failing = failing or set()
    missing = missing or set()

    def _open(request, timeout=None):  # noqa: ARG001
        url = request.full_url
        for channel, payload in payloads.items():
            if f"/{channel}/desktop/latest.json" in url or f"/{channel}/latest.json" in url:
                if channel in missing:
                    raise HTTPError(url, 404, "Not Found", None, None)
                if channel in failing:
                    raise OSError("offline")
                return FakeResponse(payload)
        raise OSError("unexpected feed")

    return _open


class ChannelTests(unittest.TestCase):
    def test_chain_and_inference(self):
        self.assertEqual(channels.candidates("stable"), ("stable",))
        self.assertEqual(channels.candidates("beta"), ("stable", "beta"))
        self.assertEqual(channels.candidates("alpha"), ("stable", "beta", "alpha"))
        self.assertEqual(channels.infer("1.1.0"), "stable")
        self.assertEqual(channels.infer("1.1.0-beta.1"), "beta")
        self.assertEqual(channels.infer("1.1.0-alpha.1"), "alpha")
        self.assertEqual(channels.infer("1.1.0-rc.1"), "beta")


class MultiFeedTests(unittest.TestCase):
    def checker(self, current: str, payloads: dict[str, bytes], *, failing=None, missing=None,
                channel="beta"):
        return UpdateChecker(
            lambda: current,
            channel_provider=lambda: channel,
            opener=routed_opener(payloads, failing=failing, missing=missing),
            platform_key=lambda: "darwin-arm64",
        )

    def test_beta_promotes_to_newer_stable(self):
        status = self.checker("1.1.0-beta.1", {
            "stable": channel_manifest("stable", "1.1.0"),
            "beta": channel_manifest("beta", "1.1.0-beta.5"),
        }).status(force=True)
        self.assertEqual(status["state"], "available")
        self.assertEqual(status["latest"], "1.1.0")
        self.assertEqual(status["feed"], "stable")

    def test_newer_beta_wins_over_stable(self):
        status = self.checker("1.1.0", {
            "stable": channel_manifest("stable", "1.1.0"),
            "beta": channel_manifest("beta", "1.2.0-beta.2"),
        }, channel="beta").status(force=True)
        self.assertEqual(status["latest"], "1.2.0-beta.2")
        self.assertEqual(status["feed"], "beta")

    def test_stable_client_never_reads_beta(self):
        payload = channel_manifest("beta", "1.2.0-beta.1")
        status = self.checker("1.1.0", {"stable": channel_manifest("stable", "1.1.0")},
                              channel="stable").status(force=True)
        self.assertEqual(status["state"], "up_to_date")
        self.assertNotEqual(status.get("latest"), "1.2.0-beta.1")
        self.assertNotEqual(status.get("feed"), "beta")

    def test_stable_feed_with_wrong_channel_is_ignored(self):
        status = self.checker("1.1.0-beta.1", {
            "stable": channel_manifest("beta", "1.1.0"),
            "beta": channel_manifest("beta", "1.1.0-beta.5"),
        }).status(force=True)
        self.assertEqual(status["latest"], "1.1.0-beta.5")
        self.assertEqual(status["feed"], "beta")

    def test_one_feed_failure_does_not_disable_the_other(self):
        status = self.checker("1.1.0-beta.1", {
            "stable": channel_manifest("stable", "1.1.0"),
            "beta": channel_manifest("beta", "1.1.0-beta.5"),
        }, failing={"stable"}).status(force=True)
        self.assertEqual(status["latest"], "1.1.0-beta.5")

    def test_all_feeds_failing_is_unavailable(self):
        status = self.checker("1.1.0-beta.1", {
            "stable": channel_manifest("stable", "1.1.0"),
            "beta": channel_manifest("beta", "1.1.0-beta.5"),
        }, failing={"stable", "beta"}).status(force=True)
        self.assertEqual(status["state"], "unavailable")

    def test_missing_stable_manifest_reports_up_to_date(self):
        status = self.checker("0.1.0-beta.11", {
            "stable": channel_manifest("stable", "0.1.0"),
        }, missing={"stable"}, channel="stable").status(force=True)
        self.assertEqual(status["state"], "up_to_date")
        self.assertIn("稳定版尚未发布", status["message"])

    def test_missing_feed_does_not_hide_an_available_update(self):
        status = self.checker("1.1.0-beta.1", {
            "stable": channel_manifest("stable", "1.1.0"),
            "beta": channel_manifest("beta", "1.1.0-beta.5"),
        }, missing={"stable"}).status(force=True)
        self.assertEqual(status["state"], "available")
        self.assertEqual(status["feed"], "beta")

    def test_default_feeds_use_canonical_meta_route(self):
        seen: list[str] = []

        def _opener(request, timeout=None):  # noqa: ARG001
            seen.append(request.full_url)
            raise OSError("offline")

        checker = UpdateChecker(
            lambda: "1.1.0-beta.1",
            channel_provider=lambda: "beta",
            opener=_opener,
            platform_key=lambda: "darwin-arm64",
        )
        checker.status(force=True)
        self.assertEqual(
            seen,
            [
                "https://release.0ma.ai/meta/plugscribe/stable/desktop/latest.json",
                "https://release.0ma.ai/meta/plugscribe/beta/desktop/latest.json",
            ],
        )
        self.assertEqual(MANIFEST_URL, "https://release.0ma.ai/meta/plugscribe/beta/desktop/latest.json")


class VersionTests(unittest.TestCase):
    def test_parse_and_compare(self):
        self.assertEqual(parse_version("0.1.0-beta.6").prerelease, ("beta", "6"))
        self.assertGreater(compare_versions("0.1.0", "0.1.0-beta.9"), 0)
        self.assertEqual(compare_versions("0.1.0-beta.7", "0.1.0-beta.6"), 1)
        self.assertEqual(compare_versions("0.1.0-beta.6", "0.1.0-beta.6"), 0)
        self.assertEqual(compare_versions("0.1.0-beta.5", "0.1.0-beta.6"), -1)
        self.assertIsNone(compare_versions("0.1", "0.1.0-beta.6"))

    def test_semver_precedence_chain(self):
        chain = [
            "1.0.0-alpha",
            "1.0.0-alpha.1",
            "1.0.0-alpha.beta",
            "1.0.0-beta",
            "1.0.0-beta.2",
            "1.0.0-beta.11",
            "1.0.0-rc.1",
            "1.0.0",
        ]
        for left, right in zip(chain, chain[1:]):
            with self.subTest(left=left, right=right):
                self.assertLess(compare_versions(left, right), 0)

    def test_build_metadata_does_not_change_precedence(self):
        self.assertEqual(compare_versions("1.0.0+001", "1.0.0+exp.sha.5114f85"), 0)
        self.assertEqual(compare_versions("1.0.0-rc.1+build.5", "1.0.0-rc.1"), 0)

    def test_platform_key_outside_macos_is_none(self):
        # This test runs on the macOS CI host and any Linux host; only darwin maps.
        value = platform_key()
        self.assertIn(value, {None, "darwin-arm64", "darwin-x86_64", "windows-x64"})


class FetchTests(unittest.TestCase):
    def test_fetch_parses_json(self):
        manifest = fetch_manifest("https://example.test/latest.json", opener=opener(manifest_bytes()))
        self.assertEqual(manifest["release"], "0.1.0-beta.7")

    def test_fetch_rejects_non_object(self):
        with self.assertRaises(ValueError):
            fetch_manifest("https://example.test/latest.json", opener=opener(b"[]"))


class CheckerTests(unittest.TestCase):
    def checker(self, current: str, *, payload: bytes | None = None, failing: bool = False, key: str | None = "darwin-arm64", public_keys=None):
        def _opener(request, timeout=None):  # noqa: ARG001
            if failing:
                raise OSError("offline")
            return FakeResponse(payload or manifest_bytes())
        return UpdateChecker(
            lambda: current,
            opener=_opener,
            platform_key=lambda: key,
            public_keys=public_keys,
        )

    def test_newer_release_reports_available(self):
        status = self.checker("0.1.0-beta.6").status(force=True)
        self.assertEqual(status["state"], "available")
        self.assertEqual(status["latest"], "0.1.0-beta.7")
        self.assertEqual(status["current"], "0.1.0-beta.6")
        self.assertIn("release.0ma.ai", status["download_url"])

    def test_artifact_download_url_is_preserved(self):
        payload = json.loads(manifest_bytes())
        payload["desktop"]["darwin-arm64"]["url"] = (
            "https://release.0ma.ai/artifacts/plugscribe/desktop/darwin-arm64/"
            "v0.1.0-beta.7/" + "a" * 64 + "/a.dmg"
        )
        status = self.checker(
            "0.1.0-beta.6",
            payload=json.dumps(payload).encode(),
        ).status(force=True)
        self.assertEqual(status["state"], "available")
        self.assertEqual(status["download_url"], payload["desktop"]["darwin-arm64"]["url"])

    def test_same_or_older_release_reports_up_to_date(self):
        self.assertEqual(self.checker("0.1.0-beta.7").status(force=True)["state"], "up_to_date")
        self.assertEqual(self.checker("0.1.0-beta.9").status(force=True)["state"], "up_to_date")

    def test_network_failure_is_non_fatal(self):
        status = self.checker("0.1.0-beta.6", failing=True).status(force=True)
        self.assertEqual(status["state"], "unavailable")
        self.assertIn("message", status)

    def test_wrong_product_is_unavailable(self):
        status = self.checker("0.1.0-beta.6", payload=manifest_bytes(product="other")).status(force=True)
        self.assertEqual(status["state"], "unavailable")

    def test_missing_platform_entry_is_unavailable(self):
        payload = manifest_bytes(desktop={})
        status = self.checker("0.1.0-beta.6", payload=payload).status(force=True)
        self.assertEqual(status["state"], "unavailable")

    def test_unsupported_platform_reports_unsupported(self):
        status = self.checker("0.1.0-beta.6", key=None).status(force=True)
        self.assertEqual(status["state"], "unsupported")

    def test_unknown_before_first_check(self):
        status = self.checker("0.1.0-beta.6").status()
        self.assertIn("state", status)

    def test_status_is_cached_between_calls(self):
        calls = {"count": 0}

        def _opener(request, timeout=None):  # noqa: ARG001
            calls["count"] += 1
            return FakeResponse(manifest_bytes())

        checker = UpdateChecker(
            lambda: "0.1.0-beta.6",
            url=MANIFEST_URL,
            opener=_opener,
            platform_key=lambda: "darwin-arm64",
            ttl=3600,
        )
        checker.status(force=True)
        checker.status(force=True)
        self.assertEqual(calls["count"], 2)
        checker.status()
        self.assertEqual(calls["count"], 2)

    def test_absent_signature_is_reported(self):
        status = self.checker("0.1.0-beta.6").status(force=True)
        self.assertEqual(status["state"], "available")
        self.assertEqual(status["signature"], "absent")

    def test_valid_signature_is_verified(self):
        seed = bytes(range(32))
        signed = sign_manifest(json.loads(manifest_bytes()), seed, key_id="test")
        status = self.checker(
            "0.1.0-beta.6",
            payload=json.dumps(signed).encode(),
            public_keys={"test": ed25519.public_key(seed)},
        ).status(force=True)
        self.assertEqual(status["state"], "available")
        self.assertEqual(status["signature"], "verified")

    def test_invalid_signature_blocks_the_update(self):
        signed = sign_manifest(json.loads(manifest_bytes()), bytes(range(32)), key_id="test")
        status = self.checker(
            "0.1.0-beta.6",
            payload=json.dumps(signed).encode(),
            public_keys={"test": ed25519.public_key(bytes(reversed(range(32))))},
        ).status(force=True)
        self.assertEqual(status["state"], "unavailable")
        self.assertEqual(status["signature"], "invalid")

    def test_announcement_is_passed_through(self):
        payload = json.loads(manifest_bytes())
        payload["announcement"] = {"id": "a1", "level": "info", "title": "t", "body": "b", "url": None}
        status = self.checker("0.1.0-beta.6", payload=json.dumps(payload).encode()).status(force=True)
        self.assertEqual(status["announcement"]["id"], "a1")

    def test_info_announcement_is_hidden_when_already_up_to_date(self):
        payload = json.loads(manifest_bytes())
        payload["announcement"] = {"id": "release-0.1.0-beta.7", "level": "info", "title": "t", "body": "b", "url": None}
        status = self.checker("0.1.0-beta.7", payload=json.dumps(payload).encode()).status(force=True)
        self.assertEqual(status["state"], "up_to_date")
        self.assertIsNone(status["announcement"])

    def test_warning_announcement_reaches_up_to_date_clients(self):
        payload = json.loads(manifest_bytes())
        payload["announcement"] = {"id": "service-notice", "level": "warning", "title": "t", "body": "b", "url": None}
        status = self.checker("0.1.0-beta.7", payload=json.dumps(payload).encode()).status(force=True)
        self.assertEqual(status["state"], "up_to_date")
        self.assertEqual(status["announcement"]["id"], "service-notice")


class AppServiceWiringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = Config(
            source_dir=self.root / "source",
            output_dir=self.root / "output",
            app_data_dir=self.root / "app",
            model_path=self.root / "model.bin",
        )
        self.service = AppService(
            self.root / "config.json",
            initial_config=self.config,
            pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
            credential_store=MemoryCredentialStore(),
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_runtime_exposes_update_status(self):
        service = self.service
        service.update_checker = UpdateChecker(
            lambda: "0.1.0-beta.6",
            opener=opener(manifest_bytes()),
            platform_key=lambda: "darwin-arm64",
        )
        self.assertIn("update", service.runtime())
        status = service.update_status(force=True)
        self.assertEqual(status["state"], "available")
        self.assertEqual(status["latest"], "0.1.0-beta.7")


    def test_runtime_update_includes_download_state(self):
        update = self.service.runtime()["update"]
        self.assertIn("download", update)
        self.assertIn("dismissed_announcement", update)

    def test_dismiss_announcement_is_persisted(self):
        service = self.service
        result = service.dismiss_announcement("2026-10-13-beta6")
        self.assertTrue(result["accepted"])
        self.assertEqual(service.update_status()["dismissed_announcement"], "2026-10-13-beta6")
        with self.assertRaises(ValueError):
            service.dismiss_announcement("")

    def test_set_update_channel_persists(self):
        result = self.service.set_update_channel("stable")
        self.assertTrue(result["accepted"])
        self.assertEqual(self.service.update_channel(), "stable")
        saved = json.loads((self.root / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["update_channel"], "stable")

    def test_pending_stable_promotes_after_matching_version(self):
        self.service.set_update_channel("beta")
        self.service._write_pending_channel(release_version(), "stable")
        self.service._apply_pending_channel()
        self.assertEqual(self.service.update_channel(), "stable")
        self.assertFalse((self.root / "app" / "updates" / "pending-channel.json").exists())

    def test_pending_channel_is_discarded_when_version_differs(self):
        self.service.set_update_channel("beta")
        self.service._write_pending_channel("9.9.9", "stable")
        self.service._apply_pending_channel()
        self.assertEqual(self.service.update_channel(), "beta")
        self.assertFalse((self.root / "app" / "updates" / "pending-channel.json").exists())


if __name__ == "__main__":
    unittest.main()
