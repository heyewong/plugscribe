from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path

from plugscribe import ed25519
from plugscribe.update_signing import PUBLIC_KEYS, canonical_bytes, sign_manifest, verify_manifest

SEED = bytes(range(32))
PUBLIC = ed25519.public_key(SEED)


def manifest() -> dict:
    return {
        "schema": 1,
        "product": "plugscribe",
        "channel": "beta",
        "release": "0.1.0-beta.7",
        "published_at": "2026-10-13T11:23:01Z",
        "desktop": {
            "darwin-arm64": {
                "filename": "PlugScribe-unsigned-arm64.dmg",
                "url": "https://release.0ma.ai/dl/plugscribe/beta/v0.1.0-beta.7/" + "a" * 64 + "/PlugScribe-unsigned-arm64.dmg",
                "size": 1,
                "sha256": "a" * 64,
            }
        },
    }


class CanonicalBytesTests(unittest.TestCase):
    def test_signature_field_is_excluded_and_encoding_is_stable(self):
        value = manifest()
        canonical = canonical_bytes(value)
        self.assertNotIn(b'"signature"', canonical)
        signed = dict(value, signature={"algorithm": "ed25519", "key_id": None, "value": "AAAA"})
        self.assertEqual(canonical_bytes(signed), canonical)
        self.assertEqual(canonical, json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode())


class SignVerifyTests(unittest.TestCase):
    def test_round_trip(self):
        signed = sign_manifest(manifest(), SEED, key_id="test")
        self.assertEqual(signed["signature"]["algorithm"], "ed25519")
        self.assertEqual(len(base64.b64decode(signed["signature"]["value"])), 64)
        self.assertEqual(verify_manifest(signed, {"test": PUBLIC}), "verified")

    def test_invalid_signatures_are_reported(self):
        value = manifest()
        self.assertEqual(verify_manifest(value, {"test": PUBLIC}), "absent")
        self.assertEqual(verify_manifest(value, {}), "absent")

        other = ed25519.public_key(bytes(reversed(range(32))))
        signed = sign_manifest(value, SEED, key_id="test")
        self.assertEqual(verify_manifest(signed, {"test": other}), "invalid")

        tampered = {**signed, "release": "0.1.0-beta.8"}
        self.assertEqual(verify_manifest(tampered, {"test": PUBLIC}), "invalid")

        bad = {**value, "signature": {"algorithm": "rsa", "key_id": None, "value": "AAAA"}}
        self.assertEqual(verify_manifest(bad, {None: PUBLIC}), "invalid")
        bad = {**value, "signature": {"algorithm": "ed25519", "key_id": None, "value": "not base64!!"}}
        self.assertEqual(verify_manifest(bad, {None: PUBLIC}), "invalid")
        bad = {**value, "signature": {"algorithm": "ed25519", "key_id": "unknown", "value": base64.b64encode(b"\x00" * 64).decode()}}
        self.assertEqual(verify_manifest(bad, {"test": PUBLIC}), "invalid")

    def test_unknown_key_id_falls_back_to_default(self):
        signed = sign_manifest(manifest(), SEED, key_id="rotated")
        self.assertEqual(verify_manifest(signed, {None: PUBLIC}), "verified")

    def test_embedded_public_key_is_well_formed(self):
        self.assertTrue(PUBLIC_KEYS)
        for key in PUBLIC_KEYS.values():
            self.assertEqual(len(key), 32)


class CommandLineTests(unittest.TestCase):
    def test_keygen_sign_verify_round_trip(self):
        import importlib.util
        import sys

        path = Path(__file__).parents[1] / "packaging/update/sign_manifest.py"
        spec = importlib.util.spec_from_file_location("plugscribe_sign_manifest", path)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            private = root / "signing.key"
            target = root / "release.json"
            self.assertEqual(module.main(["keygen", "--private-key", str(private)]), 0)
            if os.name != "nt":
                self.assertEqual(oct(private.stat().st_mode & 0o777), oct(0o600))
            public_hex = ed25519.public_key(bytes.fromhex(private.read_text().strip())).hex()
            target.write_text(json.dumps(manifest()), encoding="utf-8")
            self.assertEqual(module.main(["sign", "--private-key", str(private), "--key-id", "k1", "--manifest", str(target)]), 0)
            self.assertEqual(module.main(["verify", "--public-key", public_hex, "--manifest", str(target)]), 0)
            # refuses to overwrite an existing key
            self.assertNotEqual(module.main(["keygen", "--private-key", str(private)]), 0)


if __name__ == "__main__":
    unittest.main()
