"""Sign and verify the PlugScribe beta manifest with Ed25519.

The release pipeline signs ``latest.json`` / ``release.json`` with a private key
held by the maintainer; the desktop client verifies with an embedded public key
before it trusts any download URL or hash. The signed bytes are the manifest with
the ``signature`` field removed (canonical JSON), matching the contract in
``0ma-release/docs/contracts/plugscribe-beta-manifest.md``.
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any, Mapping

from . import ed25519

ALGORITHM = "ed25519"
_SIGNATURE_BYTES = 64

# key_id -> 32-byte public key. ``None`` is the default used by signatures
# without a key_id. The private key never ships; only public keys live here.
PUBLIC_KEYS: dict[str | None, bytes] = {
    "plugscribe-update-2026": bytes.fromhex("730499c8ff91ea93a1d0548a6a2678ce26de588d892afd0fd3b0eedaeb282a3c"),
}


def canonical_bytes(manifest: Mapping[str, Any]) -> bytes:
    """Bytes the Ed25519 ``signature`` covers (signature field removed)."""
    body = {key: value for key, value in manifest.items() if key != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sign_manifest(manifest: Mapping[str, Any], seed: bytes, *, key_id: str | None = None) -> dict[str, Any]:
    """Return a copy of ``manifest`` carrying an Ed25519 ``signature``."""
    signature = ed25519.sign(canonical_bytes(manifest), seed)
    signed = dict(manifest)
    signed["signature"] = {
        "algorithm": ALGORITHM,
        "key_id": key_id,
        "value": base64.b64encode(signature).decode("ascii"),
    }
    return signed


def verify_manifest(manifest: Any, public_keys: Mapping[Any, bytes] | None = None) -> str:
    """Return ``verified`` / ``absent`` / ``invalid`` for the manifest signature."""
    if not isinstance(manifest, dict):
        return "invalid"
    signature = manifest.get("signature")
    if signature is None:
        return "absent"
    if not isinstance(signature, dict) or signature.get("algorithm") != ALGORITHM:
        return "invalid"
    keys = PUBLIC_KEYS if public_keys is None else public_keys
    public = keys.get(signature.get("key_id"))
    if public is None:
        public = keys.get(None)
    if not isinstance(public, bytes) or len(public) != 32:
        return "invalid"
    raw = signature.get("value")
    if not isinstance(raw, str):
        return "invalid"
    try:
        decoded = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        return "invalid"
    if len(decoded) != _SIGNATURE_BYTES:
        return "invalid"
    try:
        payload = canonical_bytes(manifest)
    except (TypeError, ValueError):
        return "invalid"
    return "verified" if ed25519.verify(decoded, payload, public) else "invalid"
